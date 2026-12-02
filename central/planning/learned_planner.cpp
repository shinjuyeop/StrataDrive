#include "learned_planner.hpp"

#include <algorithm>
#include <chrono>
#include <cmath>
#include <condition_variable>
#include <mutex>
#include <thread>
#include <tuple>

namespace stratadrive::central {
namespace {
constexpr std::array offsets{.5,1.,2.,3.,4.,6.,8.,12.};
constexpr std::array<unsigned,6> classes{0,1,2,3,5,7};
using Clock=std::chrono::steady_clock;
constexpr auto wall_budget=std::chrono::milliseconds(10);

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
        LearnedInference inference;
        Clock::time_point finished;
        std::uint64_t enqueue_to_finish_ns;
    };
    const PlanningRoute& route;
    const MetricWorldModel& world;
    std::optional<PlanGate> gate;
    std::optional<LearnedAudit> previous,pending;
    std::optional<LearnedCompletion> discarded;
    std::optional<Release> original;
    std::array<LearnedRow,12> rows{};
    LocalizationStamp last_pose{},last_scene{};
    MetricPairIdentity last_pair{};
    std::uint64_t sequence=0,last_release=0,gate_release=0;
    Clock::time_point deadline;
    const std::chrono::nanoseconds wait;
    std::mutex mutex;
    std::condition_variable cv;
    std::optional<Job> job;
    std::optional<Result> result;
    bool initialized=false,model_available=false,busy=false,stopping=false;
    std::thread worker;

    State(const std::filesystem::path& manifest,const PlanningRoute& r,const MetricWorldModel& w,
            std::chrono::nanoseconds budget):
        route(r),world(w),wait(std::clamp(budget,std::chrono::nanoseconds::zero(),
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
            const auto inferred=model?model->infer(work.tensor):LearnedInference{};
            const auto finished=Clock::now();
            lock.lock();
            const auto latency=std::chrono::duration_cast<std::chrono::nanoseconds>(finished-work.submitted).count();
            result=Result{work.sequence,model?model->revision():0,inferred,finished,static_cast<std::uint64_t>(latency)};
            busy=false;
            cv.notify_one();
        }
    }

    void collect_discarded() {
        if(!result || (pending && pending->sequence==result->sequence))return;
        discarded=LearnedCompletion{result->sequence,result->inference.wall_ns,result->enqueue_to_finish_ns,
            result->inference.status};
        result.reset();
    }

    void conclude() {
        if(pending->status!=LearnedStatus::Accepted)gate.reset();
        previous=std::move(pending);
        pending.reset();
        original.reset();
    }
};

LearnedShadow::LearnedShadow(const std::filesystem::path& path,const PlanningRoute& route,const MetricWorldModel& world,
        std::chrono::nanoseconds simulation_wait):
    state_(std::make_unique<State>(path,route,world,simulation_wait)) {}
LearnedShadow::~LearnedShadow()=default;
bool LearnedShadow::wait_until_loaded(std::chrono::milliseconds timeout) {
    auto& s=*state_;
    std::unique_lock lock(s.mutex);
    return s.cv.wait_for(lock,timeout,[&]{return s.initialized;});
}

void LearnedShadow::release(std::uint64_t now,const LocalizationSnapshot* pose,const MetricScene* scene,
        const LocalizationSnapshot* capture,const AvailableForce* force,const LocalizationImu* imu) {
    auto& s=*state_;
    if(s.pending) {s.pending->status=LearnedStatus::Timeout;s.conclude();}
    auto& audit=s.pending.emplace();
    audit.sequence=++s.sequence;audit.release_ns=now;audit.scheduled_ns=now+kPlanSlotNs;
    const auto hard_gap=s.last_release && now-s.last_release!=kPlannerPeriodNs;
    s.last_release=now;
    std::move(s.rows.begin()+1,s.rows.end(),s.rows.begin());
    auto& newest=s.rows.back();
    newest={};
    if(!pose || !scene || !capture || !force || !imu) {
        audit.status=LearnedStatus::Input;return;
    }
    if(hard_gap || (s.last_pose.frame && (pose->stamp.epoch!=s.last_pose.epoch ||
       pose->stamp.clock!=s.last_pose.clock || pose->stamp.frame<=s.last_pose.frame ||
       pose->stamp.source_ns<=s.last_pose.source_ns || !same_pair(scene->pair,s.last_pair) ||
       scene->capture.frame<s.last_scene.frame || scene->capture.source_ns<s.last_scene.source_ns ||
       ((scene->capture.frame==s.last_scene.frame)!=(scene->capture.source_ns==s.last_scene.source_ns))))) {
        s.rows={};s.last_pose={};s.last_scene={};s.last_pair={};audit.status=LearnedStatus::Identity;return;
    }
    s.last_pose=pose->stamp;s.last_scene=scene->capture;s.last_pair=scene->pair;
    audit.expires_ns=std::min(now+kPlanLifetimeNs,scene->expires_ns);
    if(audit.scheduled_ns>=audit.expires_ns) {audit.status=LearnedStatus::Expired;return;}
    const PlanningInput input{now,*pose,*scene,*capture,*force};
    newest=pack_learned_row(input,s.route,s.world,*imu);
    audit.row=newest;
    if(newest.history_mask==0) {audit.status=LearnedStatus::Input;return;}
    if(std::any_of(s.rows.begin(),s.rows.end(),[](const auto& row){return row.history_mask==0;}))
        return;
    std::lock_guard lock(s.mutex);
    if(!s.model_available) {audit.status=LearnedStatus::Unavailable;return;}
    if(s.busy) {audit.status=LearnedStatus::Timeout;return;}
    s.original.emplace(State::Release{*pose,*capture,*scene,*force});
    s.collect_discarded();
    const auto tensor=stack_learned_rows(s.rows);
    const auto submitted=Clock::now();
    s.job=State::Job{audit.sequence,tensor,submitted};
    s.busy=true;
    s.deadline=submitted+s.wait;
    audit.status=LearnedStatus::Timeout;
    s.cv.notify_one();
}

void LearnedShadow::admit(std::uint64_t now,const LocalizationSnapshot* pose,const MetricScene* scene,
        const AvailableForce* force) {
    auto& s=*state_;
    if(!s.pending || now<s.pending->scheduled_ns) {
        std::lock_guard lock(s.mutex);
        s.collect_discarded();
        return;
    }
    auto& audit=*s.pending;
    if(!s.original) {s.conclude();return;}
    audit.admission_ns=now;
    if(now!=audit.scheduled_ns || now>=audit.expires_ns) {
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
    std::optional<State::Result> result;
    {
        std::unique_lock lock(s.mutex);
        // Simulation barrier only. A completed result still carries its measured wall time.
        s.cv.wait_until(lock,s.deadline,[&]{return s.result && s.result->sequence==audit.sequence;});
        if(s.result && s.result->sequence==audit.sequence) {
            result=std::move(s.result);
            s.result.reset();
        }
    }
    if(!result) {s.conclude();return;}
    audit.wall_ns=result->inference.wall_ns;
    if(result->finished>s.deadline) {s.conclude();return;}
    audit.status=result->inference.status;
    if(audit.status!=LearnedStatus::Accepted) {s.conclude();return;}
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
    if(!s.gate || s.gate_release+kPlannerPeriodNs!=audit.release_ns)s.gate.emplace(s.route);
    const auto approved=s.gate->evaluate(p,input,s.world,audit.gate_reason);
    s.gate_release=audit.release_ns;
    if(!approved) audit.status=LearnedStatus::GateRejected;
    else if(!approved->usable(now,*pose,*force)) {
        audit.status=LearnedStatus::GateRejected;audit.gate_reason=PlanReason::Deadline;
    }
    s.conclude();
}

const std::optional<LearnedAudit>& LearnedShadow::audit() const noexcept {return state_->previous;}
const std::optional<LearnedCompletion>& LearnedShadow::discarded_completion() const noexcept {
    return state_->discarded;
}
} // namespace stratadrive::central
