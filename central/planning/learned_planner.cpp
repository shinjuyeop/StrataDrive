#include "learned_planner.hpp"

#include <algorithm>
#include <chrono>
#include <cmath>
#include <condition_variable>
#include <limits>
#include <mutex>
#include <thread>
#include <tuple>
#ifdef __linux__
#include <charconv>
#include <fcntl.h>
#include <sys/resource.h>
#include <time.h>
#include <unistd.h>
#endif

namespace stratadrive::central {
namespace {
constexpr std::array offsets{.5,1.,2.,3.,4.,6.,8.,12.};
constexpr std::array<unsigned,6> classes{0,1,2,3,5,7};
using Clock=std::chrono::steady_clock;
constexpr auto wall_budget=std::chrono::milliseconds(10);

struct ThreadUsage {
    std::uint64_t cpu_ns,voluntary,involuntary;
    std::optional<std::uint64_t> runqueue;
};

#ifdef __linux__
// Open once, on this worker. A failed or incomplete read is not a zero wait.
struct SchedulerStats {
    const int fd=open("/proc/thread-self/schedstat",O_RDONLY|O_CLOEXEC);
    ~SchedulerStats() {if(fd>=0)close(fd);}

    std::optional<std::uint64_t> delay() const {
        if(fd<0)return {};
        char buf[96];
        const auto n=pread(fd,buf,sizeof(buf),0);
        if(n<=0 || buf[n-1]!='\n')return {};
        std::uint64_t value=0;
        const auto runtime=std::from_chars(buf,buf+n,value);
        if(runtime.ec!=std::errc{} || runtime.ptr==buf+n || *runtime.ptr!=' ')return {};
        const auto wait=std::from_chars(runtime.ptr+1,buf+n,value);
        if(wait.ec!=std::errc{} || wait.ptr==buf+n || *wait.ptr!=' ')return {};
        return value;
    }
};
#endif

std::optional<ThreadUsage> thread_usage() {
#if defined(__linux__) && defined(RUSAGE_THREAD)
    static thread_local const SchedulerStats scheduler;
    rusage usage{};
    timespec cpu{};
    if(getrusage(RUSAGE_THREAD,&usage)==0 && clock_gettime(CLOCK_THREAD_CPUTIME_ID,&cpu)==0)
        return ThreadUsage{static_cast<std::uint64_t>(cpu.tv_sec)*1000000000ULL+cpu.tv_nsec,
            static_cast<std::uint64_t>(usage.ru_nvcsw),static_cast<std::uint64_t>(usage.ru_nivcsw),
            scheduler.delay()};
#endif
    return std::nullopt;
}

std::uint64_t timestamp_ns(Clock::time_point time) {
    return std::chrono::duration_cast<std::chrono::nanoseconds>(time.time_since_epoch()).count();
}

// Retain the largest feasible portion of every learned velocity. The lower
// envelope is reachable under the currently guaranteed friction braking.
// Scope the adjustment to observed obstacles and keep the full independent
// PlanGate assessment after projection.
std::optional<double> bound_obstacle_plan(PlanCandidate& plan,const PlanningInput& input,
        const PlanningLimits& limits,const PlanningRoute& route) {
    const auto original=plan.trajectory;
    const double decel=limits.deceleration_mps2;
    const double budget=std::min(limits.clear_m,limits.obstacle_gap_m)-1.-.03;
    // Leave enough time for the next 10Hz observation, in addition to the
    // existing protection-response and current source age allowance.
    const double reaction=.35+double(input.now_ns-input.scene.capture.source_ns)*1e-9;
    const auto fits=[&](double retained,std::array<TrajectoryPoint,21>& projected) {
        double travelled=0,previous=original.front().v_mps;
        projected.front()=original.front();
        for(std::size_t i=1;i<original.size();++i) {
            const double lower=std::max(0.,original.front().v_mps-.1*i*decel);
            const double v=lower+retained*(original[i].v_mps-lower);
            travelled+=.05*(previous+v);
            if(travelled+v*reaction+v*v/(2*decel)>budget)return false;
            auto point=route.point(input.pose,limits.progress_m,travelled);
            point.v_mps=v;
            if(!route.footprint_supported(input,point,1))return false;
            projected[i]=point;
            previous=v;
        }
        return true;
    };
    std::array<TrajectoryPoint,21> attempt{},best{};
    if(fits(1,attempt))return 1.;
    if(!fits(0,best))return std::nullopt;
    double lo=0,hi=1;
    for(unsigned i=0;i<12;++i) {
        const double middle=.5*(lo+hi);
        if(fits(middle,attempt)) {lo=middle;best=attempt;}
        else hi=middle;
    }
    if(lo==0)return std::nullopt;
    plan.trajectory=best;
    plan.target_speed_mps=best[2].v_mps;
    return lo;
}

LearnedAudit::Following shape_following_plan(PlanCandidate& plan,const PlanningInput& input,
        const PlanningLimits& limits,const PlanningRoute& route) noexcept {
    constexpr double step=.1,reserve=1.03,headway=1.60,closing_time=2.20,learned_weight=.30;
    // Keep the current scene age, one RGB/Depth period, the existing 250 ms
    // protection allowance and 200 ms for normal brake buildup.
    const double delay=.55+double(input.now_ns-input.scene.capture.source_ns)*1e-9;
    const double braking=limits.deceleration_mps2;
    const double budget=std::max(0.,std::min(limits.clear_m,limits.obstacle_gap_m)-reserve);
    const double response=braking*delay;
    const double stopping_limit=std::sqrt(response*response+2*braking*budget)-response;
    const double lead=limits.lead_speed_mps;
    const double desired_gap=reserve+headway*lead+lead*lead/(2*braking);
    const double pace=std::clamp(lead+(limits.obstacle_gap_m-desired_gap)/closing_time,0.,limits.speed_cap_mps);
    const auto original=plan.trajectory;
    const auto shape=[&](bool neutral) {
        auto points=original;
        double travel=0,previous=original.front().v_mps;
        const double half_step=braking*step*.5;
        for(std::size_t i=1;i<points.size();++i) {
            const double raw=neutral?original.front().v_mps:original[i].v_mps;
            const double follow=raw>pace?pace+learned_weight*(raw-pace):raw;
            const double room=std::max(0.,budget-travel);
            // Solve the next trapezoid and its residual stopping distance at
            // the same endpoint, preserving the observed frontier.
            const double tail=std::max(0.,std::sqrt(std::max(0.,
                half_step*half_step+2*braking*room-2*half_step*previous))-half_step);
            const double velocity=std::clamp(std::min({follow,stopping_limit,tail}),
                std::max(0.,previous-braking*step),
                std::min(std::max(original.front().v_mps,limits.speed_cap_mps),previous+limits.acceleration_mps2*step));
            travel+=step*.5*(previous+velocity);
            points[i]=route.point(input.pose,limits.progress_m,travel);
            points[i].v_mps=velocity;
            previous=velocity;
        }
        return points;
    };
    plan.trajectory=shape(false);
    plan.target_speed_mps=plan.trajectory[2].v_mps;
    const auto neutral=shape(true);
    return {pace,stopping_limit,neutral[1].v_mps,neutral[2].v_mps,neutral.back().x_m,neutral.back().y_m};
}

template<std::size_t N,class... T>
std::array<float,N> floats(T... values) {return {static_cast<float>(values)...};}
}

LearnedRow pack_learned_row(const PlanningInput& in,const PlanningRoute& route,const MetricWorldModel& world,
        const LocalizationImu& imu) {
    LearnedRow row;
    const auto& pose=in.pose;
    const auto& scene=in.scene;
    const auto& force=in.force;
    const auto limits=route.limits(in,world);
    if(limits.speed_cap_mps<=0 || scene.status==MetricStatus::Unavailable ||
       imu.stamp.source_ns!=pose.imu_ns || !imu.stamp.source_ns || imu.stamp.source_ns>in.now_ns ||
       in.now_ns-imu.stamp.source_ns>20000000 || imu.stamp.epoch!=pose.stamp.epoch ||
       imu.stamp.clock!=pose.stamp.clock || imu.stamp.frame>pose.stamp.frame)
        return row;
    const auto projection=route.project(pose);
    row.ego=floats<10>(pose.state[3],imu.ax_mps2,pose.yaw_rate_rad_s,projection.cross_m,
        projection.heading_error_rad,limits.speed_cap_mps,force.propulsion_n,force.braking_n,
        force.road_load_min_n,force.road_load_max_n);
    std::array<std::optional<TrajectoryPoint>,8> waypoints;
    for(std::size_t i=0;i<offsets.size();++i) {
        waypoints[i]=route.lookahead(pose,projection.progress_m,offsets[i]);
        if(!waypoints[i])continue;
        const auto& p=*waypoints[i];
        const auto f=floats<4>(p.x_m,p.y_m,p.yaw_rad,limits.speed_cap_mps);
        std::copy(f.begin(),f.end(),row.route.begin()+4*i);
        row.route_mask[i]=1;
    }
    struct Ranked {
        std::tuple<bool,double,std::uint64_t> key{};
        std::array<float,18> features{};
        bool velocity=false;
    };
    std::array<Ranked,MetricScene{}.tracks.size()> sorted{};
    std::size_t count=0;
    const auto c=std::cos(projection.heading_error_rad),s=std::sin(projection.heading_error_rad);
    for(std::size_t i=0;i<scene.count;++i) {
        const auto& t=scene.tracks[i];
        const auto relative=world.relative(scene,t,pose,in.now_ns,true);
        if(!relative)continue;
        auto& out=sorted[count++];
        const auto& p=relative->surface_ego_m;
        const auto& sigma=relative->sigma_position_m;
        const double age=(in.now_ns-t.source_ns)*1e-9;
        const auto v=relative->velocity_relative_mps;
        const double along=c*p.x-s*p.y,lateral=s*p.x+c*p.y;
        const double motion=v?0:t.unknown_speed_bound_mps*age;
        double route_y=0,distance=1.e9;
        for(const auto& point:waypoints) {
            if(!point)continue;
            const double error=std::abs(c*point->x_m-s*point->y_m-along);
            if(error<distance) {distance=error;route_y=s*point->x_m+c*point->y_m;}
        }
        const bool intersects=along+t.half_length_m+2*sigma.x+motion>=0 &&
            std::abs(lateral-route_y)<=.94+t.half_width_m+2*sigma.y+motion;
        out.key={!intersects,std::max(0.,along-2*sigma.x-motion),t.track_id};
        out.features=floats<18>(p.x,p.y,v?v->x:0,v?v->y:0,sigma.x,sigma.y,
            v?t.sigma_velocity_mps.x:0,v?t.sigma_velocity_mps.y:0,t.confidence,age,t.half_width_m,t.half_length_m);
        for(std::size_t col=0;col<classes.size();++col)out.features[12+col]=classes[col]==t.class_id;
        out.velocity=v.has_value();
    }
    const auto used=std::min(count,row.object_mask.size());
    std::partial_sort(sorted.begin(),sorted.begin()+used,sorted.begin()+count,
        [](const auto& a,const auto& b){return a.key<b.key;});
    for(std::size_t i=0;i<used;++i) {
        std::copy(sorted[i].features.begin(),sorted[i].features.end(),row.objects.begin()+18*i);
        row.object_mask[i]=1;row.velocity_mask[i]=sorted[i].velocity;
    }
    row.history_mask=1;
    return row;
}

LearnedTensor stack_learned_rows(const std::array<LearnedRow,12>& rows) {
    LearnedTensor input;
    auto out=input.values.begin();
    for(const auto& r:rows)out=std::copy(r.ego.begin(),r.ego.end(),out);
    for(const auto& r:rows)out=std::copy(r.route.begin(),r.route.end(),out);
    for(const auto& r:rows)out=std::copy(r.objects.begin(),r.objects.end(),out);
    for(const auto& r:rows)*out++=r.history_mask;
    for(const auto& r:rows)out=std::copy(r.route_mask.begin(),r.route_mask.end(),out);
    for(const auto& r:rows)out=std::copy(r.object_mask.begin(),r.object_mask.end(),out);
    for(const auto& r:rows)out=std::copy(r.velocity_mask.begin(),r.velocity_mask.end(),out);
    return input;
}

struct LearnedShadow::State {
    struct Release {
        LocalizationSnapshot pose,capture;
        MetricScene scene;
        AvailableForce force;
    };
    struct Job {
        std::uint64_t sequence;
        LearnedTensor tensor;
        Clock::time_point submitted;
    };
    struct Result {
        std::uint64_t sequence;
        std::uint32_t revision;
        LearnedDecoder decoder;
        LearnedInference inference;
        Clock::time_point finished;
        std::uint64_t enqueue_to_finish_ns;
        std::optional<LearnedWorkerTiming> timing;
    };
    const PlanningRoute& route;
    const MetricWorldModel& world;
    PlanGate gate;
    std::optional<ValidatedPlan> approval;
    std::optional<LearnedAudit> previous,pending;
    std::optional<LearnedCompletion> discarded;
    std::optional<Release> original;
    const bool interleaved;
    std::array<std::array<LearnedRow,12>,kHistoryPhases> histories{};
    LocalizationStamp last_pose{},last_scene{};
    MetricPairIdentity last_pair{};
    std::uint64_t sequence=0,last_release=0;
    LearnedTestFault fault=LearnedTestFault::None;
    Clock::time_point deadline;
    const std::chrono::nanoseconds wait;
    std::mutex mutex;
    std::condition_variable cv;
    std::optional<Job> job;
    std::optional<Result> result;
    bool initialized=false,model_available=false,busy=false,stopping=false;
    std::thread worker;

    State(const std::filesystem::path& manifest,const PlanningRoute& r,const MetricWorldModel& w,
            std::chrono::nanoseconds budget,LearnedSchedule schedule):
        route(r),world(w),gate(r,true,schedule==LearnedSchedule::InterleavedWall?kInterleavedPeriodNs:0),
        interleaved(schedule==LearnedSchedule::InterleavedWall),wait(std::clamp(budget,std::chrono::nanoseconds::zero(),
            std::chrono::duration_cast<std::chrono::nanoseconds>(wall_budget))),
        worker([this,manifest]{run(manifest);}) {}

    ~State() {
        {std::lock_guard guard(mutex);stopping=true;}
        cv.notify_one();
        worker.join();
    }

    void run(const std::filesystem::path& manifest) {
        std::unique_ptr<LearnedModel> model;
        try {model=std::make_unique<LearnedModel>(manifest);} catch(const std::exception&) {}
        std::unique_lock lock(mutex);
        initialized=true;
        model_available=bool(model);
        cv.notify_all();
        for(;;) {
            cv.wait(lock,[&]{return stopping || job.has_value();});
            if(stopping)return;
            const auto work=std::move(*job);
            job.reset();
            lock.unlock();
            const auto started=interleaved?Clock::now():Clock::time_point{};
            const auto before=interleaved?thread_usage():std::nullopt;
            const auto inferred=model?model->infer(work.tensor):LearnedInference{};
            const auto finished=Clock::now();
            // Keep instrumentation out of the result deadline and the mutex.
            const auto after=before?thread_usage():std::nullopt;
            std::optional<LearnedWorkerTiming> timing;
            if(before && after && after->cpu_ns>=before->cpu_ns &&
                    after->voluntary>=before->voluntary && after->involuntary>=before->involuntary) {
                timing=LearnedWorkerTiming{timestamp_ns(started),timestamp_ns(finished),
                    after->cpu_ns-before->cpu_ns,after->voluntary-before->voluntary,
                    after->involuntary-before->involuntary,{}};
                if(before->runqueue && after->runqueue && *after->runqueue>=*before->runqueue)
                    timing->runqueue_ns=*after->runqueue-*before->runqueue;
            }
            lock.lock();
            const auto latency=std::chrono::duration_cast<std::chrono::nanoseconds>(finished-work.submitted).count();
            result=Result{work.sequence,model?model->revision():0,model?model->decoder():LearnedDecoder::Raw,
                inferred,finished,static_cast<std::uint64_t>(latency),timing};
            busy=false;
            cv.notify_one();
        }
    }

    void collect_discarded() {
        if(!result || (pending && pending->sequence==result->sequence))return;
        discarded=LearnedCompletion{result->sequence,result->inference.wall_ns,result->enqueue_to_finish_ns,
            result->inference.status,result->timing};
        result.reset();
    }

    void conclude() {
        if(pending->status!=LearnedStatus::Accepted)approval.reset();
        previous=std::move(pending);
        pending.reset();
        original.reset();
    }
};

LearnedShadow::LearnedShadow(const std::filesystem::path& path,const PlanningRoute& route,const MetricWorldModel& world,
        std::chrono::nanoseconds simulation_wait,LearnedSchedule schedule):
    state_(std::make_unique<State>(path,route,world,simulation_wait,schedule)) {}
LearnedShadow::~LearnedShadow()=default;
bool LearnedShadow::wait_until_loaded(std::chrono::milliseconds timeout) {
    auto& s=*state_;
    std::unique_lock lock(s.mutex);
    return s.cv.wait_for(lock,timeout,[&]{return s.initialized;});
}

void LearnedShadow::release(std::uint64_t now,const LocalizationSnapshot* pose,const MetricScene* scene,
        const LocalizationSnapshot* capture,const AvailableForce* force,const LocalizationImu* imu,LearnedTestFault fault,
        std::uint64_t prior_offer_expiry_ns,bool history_only) {
    auto& s=*state_;
    if(s.pending) {s.pending->status=LearnedStatus::Timeout;s.conclude();}
    auto& audit=s.pending.emplace();
    s.fault=fault;
    audit.sequence=++s.sequence;audit.release_ns=now;audit.scheduled_ns=now+kPlanSlotNs;
    const auto period=s.interleaved?kInterleavedPeriodNs:kPlannerPeriodNs;
    const auto hard_gap=s.last_release && now-s.last_release!=period;
    s.last_release=now;
    // Never fill a missing row by copying an adjacent phase. One original
    // model and one worker serve the staggered 12 x 50 ms histories in release order.
    if(hard_gap && s.interleaved)s.histories={};
    auto& rows=s.histories[s.interleaved?(now/period)%kHistoryPhases:0];
    std::move(rows.begin()+1,rows.end(),rows.begin());
    auto& newest=rows.back();
    newest={};
    if(!pose || !scene || !capture || !force || !imu) {
        audit.status=LearnedStatus::Input;return;
    }
    if(hard_gap || (s.last_pose.frame && (pose->stamp.epoch!=s.last_pose.epoch ||
       pose->stamp.clock!=s.last_pose.clock || pose->stamp.frame<=s.last_pose.frame ||
       pose->stamp.source_ns<=s.last_pose.source_ns || !same_pair(scene->pair,s.last_pair) ||
       scene->capture.frame<s.last_scene.frame || scene->capture.source_ns<s.last_scene.source_ns ||
       ((scene->capture.frame==s.last_scene.frame)!=(scene->capture.source_ns==s.last_scene.source_ns))))) {
        s.histories={};s.last_pose={};s.last_scene={};s.last_pair={};audit.status=LearnedStatus::Identity;return;
    }
    s.last_pose=pose->stamp;s.last_scene=scene->capture;s.last_pair=scene->pair;
    audit.expires_ns=std::min(now+kPlanLifetimeNs,scene->expires_ns);
    if(audit.scheduled_ns>=audit.expires_ns) {audit.status=LearnedStatus::Expired;return;}
    const PlanningInput input{now,*pose,*scene,*capture,*force};
    newest=pack_learned_row(input,s.route,s.world,*imu);
    audit.row=newest;
    if(newest.history_mask==0) {audit.status=LearnedStatus::Input;return;}
    if(s.interleaved && history_only && fault==LearnedTestFault::None) {
        audit.status=LearnedStatus::Sampled;
        return;
    }
    if(std::any_of(rows.begin(),rows.end(),[](const auto& row){return row.history_mask==0;}))
        return;
    if(fault==LearnedTestFault::Timeout) {audit.status=LearnedStatus::Timeout;return;}
    std::lock_guard lock(s.mutex);
    if(!s.model_available) {audit.status=LearnedStatus::Unavailable;return;}
    if(s.busy) {audit.status=LearnedStatus::Timeout;return;}
    s.original.emplace(State::Release{*pose,*capture,*scene,*force});
    s.collect_discarded();
    const auto tensor=stack_learned_rows(rows);
    const auto submitted=Clock::now();
    audit.status=LearnedStatus::Timeout;
    s.deadline=submitted+s.wait;
    if(s.interleaved) {
        // Bound the inference wait by the inputs actually used for this
        // release. A ready Classical option must still be selectable when
        // a pose ages out before the nominal 10 ms decision deadline.
        const auto until=std::min<std::uint64_t>({audit.scheduled_ns,pose->imu_ns+20000000,
            pose->wheel_ns+30000000,pose->gnss_ns+149999999,pose->stamp.source_ns+30000000,
            force->expires_ns,scene->expires_ns-kPlanSlotNs});
        const auto decision=Clock::time_point(std::chrono::nanoseconds(until));
        s.deadline=std::min(s.deadline,decision-std::chrono::milliseconds(1));
        // A previous offer is only a scheduling hint. Never use it as
        // authority. Leave two 10 ms Controller/physics intervals for
        // handover, falling back immediately if that time is already gone.
        if(prior_offer_expiry_ns>now) {
            const auto expiry=Clock::time_point(std::chrono::nanoseconds(prior_offer_expiry_ns));
            s.deadline=std::min(s.deadline,expiry-std::chrono::milliseconds(20));
        }
        // No result can finish inside an already closed window. Keep the
        // sampled row and the normal admission checks, but leave the single
        // worker available for the next release.
        if(submitted>=s.deadline) {
            audit.skipped_submit_ns=std::chrono::duration_cast<std::chrono::nanoseconds>(
                submitted.time_since_epoch()).count();
            return;
        }
        audit.submitted_ns=timestamp_ns(submitted);
    }
    s.job=State::Job{audit.sequence,tensor,submitted};
    s.busy=true;
    s.cv.notify_one();
}

void LearnedShadow::admit(std::uint64_t now,const LocalizationSnapshot* pose,const MetricScene* scene,
        const AvailableForce* force,bool profile_following) {
    auto& s=*state_;
    if(!s.pending || (!s.interleaved && now<s.pending->scheduled_ns)) {
        std::lock_guard lock(s.mutex);
        s.collect_discarded();
        return;
    }
    auto& audit=*s.pending;
    if(!s.original) {s.conclude();return;}
    audit.admission_ns=now;
    if(now<audit.release_ns || now>audit.scheduled_ns || now>=audit.expires_ns) {
        audit.status=LearnedStatus::Expired;s.conclude();return;
    }
    const auto& o=*s.original;
    if(!pose || !scene || !force || scene->status==MetricStatus::Unavailable) {
        audit.status=LearnedStatus::Input;s.conclude();return;
    }
    if(now>=scene->expires_ns) {audit.status=LearnedStatus::Expired;s.conclude();return;}
    if(pose->stamp.epoch!=o.pose.stamp.epoch || pose->stamp.clock!=o.pose.stamp.clock ||
       !same_pair(scene->pair,o.scene.pair) || scene->capture.epoch!=o.scene.capture.epoch ||
       scene->capture.clock!=o.scene.capture.clock || scene->capture.source_ns<o.scene.capture.source_ns) {
        audit.status=LearnedStatus::Identity;s.conclude();return;
    }
    if(audit.skipped_submit_ns) {s.conclude();return;}
    std::optional<State::Result> result;
    {
        std::unique_lock lock(s.mutex);
        // Wall mode caps the wait at the original release deadline less fallback time.
        s.cv.wait_until(lock,s.deadline,[&]{return s.result && s.result->sequence==audit.sequence;});
        if(s.result && s.result->sequence==audit.sequence) {
            result=std::move(s.result);
            s.result.reset();
        }
    }
    if(s.interleaved) {
        if(result)audit.worker_timing=result->timing;
        now=std::chrono::duration_cast<std::chrono::nanoseconds>(Clock::now().time_since_epoch()).count();
        audit.admission_ns=now;
        if(now>audit.scheduled_ns) {audit.status=LearnedStatus::Expired;s.conclude();return;}
    }
    if(!result) {s.conclude();return;}
    audit.wall_ns=result->inference.wall_ns;
    if(result->finished>s.deadline) {s.conclude();return;}
    audit.status=result->inference.status;
    if(audit.status!=LearnedStatus::Accepted) {s.conclude();return;}
    if(s.fault==LearnedTestFault::Invalid)result->inference.output.values[84]=std::numeric_limits<float>::quiet_NaN();
    if(!std::all_of(result->inference.output.values.begin(),result->inference.output.values.end(),
        [](float value){return std::isfinite(value);})) {
        audit.status=LearnedStatus::Numeric;s.conclude();return;
    }
    audit.raw=result->inference.output;
    const PlanningInput input{audit.release_ns,o.pose,o.scene,o.capture,o.force};
    const auto limits=s.route.limits(input,s.world);
    const auto& raw=audit.raw->values;
    auto& p=audit.candidate.emplace();
    p.kind=PlannerKind::Learned;p.model_revision=result->revision;p.normal_stop=limits.stop;
    p.sequence=audit.sequence;p.release_ns=audit.release_ns;p.expires_ns=audit.expires_ns;
    p.anchor=o.pose.stamp;p.anchor_state=o.pose.state;p.capture=o.scene.capture;p.pair=o.scene.pair;
    p.force_sequence=o.force.sequence;p.force_source_ns=o.force.source_ns;
    p.route_revision=s.route.config().revision;p.calibration_revision=o.scene.revision;
    p.target_speed_mps=raw[84];p.risk=raw[85];
    for(std::size_t i=0;i<p.trajectory.size();++i)
        p.trajectory[i]={raw[4*i],raw[4*i+1],raw[4*i+2],raw[4*i+3]};
    if(result->decoder==LearnedDecoder::ObstacleEnvelope && limits.reason==PlanReason::None && limits.obstacle) {
        audit.retained_velocity=bound_obstacle_plan(p,input,limits,s.route);
        if(!audit.retained_velocity) {
            audit.status=LearnedStatus::GateRejected;audit.gate_reason=PlanReason::Clearance;
            s.conclude();return;
        }
    }
    if(result->decoder==LearnedDecoder::Following && limits.reason==PlanReason::None && limits.moving_lead && !limits.stop) {
        const auto start=profile_following?Clock::now():Clock::time_point{};
        audit.following=shape_following_plan(p,input,limits,s.route);
        if(profile_following)
            audit.following_wall_ns=std::chrono::duration_cast<std::chrono::nanoseconds>(Clock::now()-start).count();
    }
    s.approval=s.gate.evaluate(p,input,s.world,audit.gate_reason);
    if(!s.approval) audit.status=LearnedStatus::GateRejected;
    else if(!s.approval->usable(now,*pose,*force)) {
        audit.status=LearnedStatus::GateRejected;audit.gate_reason=PlanReason::Deadline;
    }
    s.conclude();
}

const std::optional<LearnedAudit>& LearnedShadow::audit() const noexcept {return state_->previous;}
const std::optional<ValidatedPlan>& LearnedShadow::approved() const noexcept {return state_->approval;}
const std::optional<LearnedCompletion>& LearnedShadow::discarded_completion() const noexcept {
    return state_->discarded;
}
} // namespace stratadrive::central
