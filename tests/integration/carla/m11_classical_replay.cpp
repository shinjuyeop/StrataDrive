#include "m7_1f/classical_trace.hpp"
#ifdef STRATADRIVE_LEARNED_PLANNER_ORT
#include "m7_1f/learned_trace.hpp"
#include "m7_1f/wall_sample.hpp"
#endif

#include <algorithm>
#include <charconv>
#include <cmath>
#include <chrono>
#include <cstdlib>
#include <fstream>
#include <future>
#include <iomanip>
#include <iostream>
#include <stdexcept>
#include <string>
#include <thread>
#ifdef __linux__
#include <sched.h>
#endif

using namespace stratadrive::central;
using namespace stratadrive::m7_functional;
namespace {
#ifdef STRATADRIVE_LEARNED_PLANNER_ORT
// In the wall fixture the worker inherits the creating thread's mask.
// Keep both placements inside the launcher mask and leave FIFO owners alone.
void pin_live_thread(const char* variable) {
#ifdef __linux__
    const auto* value=std::getenv(variable);
    if(!value)throw std::runtime_error("missing live planner CPU");
    const auto* end=value+std::char_traits<char>::length(value);
    unsigned cpu=0;
    const auto parsed=std::from_chars(value,end,cpu);
    if(parsed.ec!=std::errc{} || parsed.ptr!=end || cpu>=CPU_SETSIZE)
        throw std::runtime_error("invalid live planner CPU");
    cpu_set_t mask;
    CPU_ZERO(&mask);
    CPU_SET(cpu,&mask);
    if(sched_setaffinity(0,sizeof(mask),&mask))
        throw std::runtime_error("live planner CPU unavailable");
#else
    (void)variable;
    throw std::runtime_error("live planner CPU placement requires Linux");
#endif
}

void worker_trace(const std::optional<LearnedWorkerTiming>& timing) {
    if(!timing)return;
    std::cout<<",\"worker_timing\":{\"started_ns\":"<<timing->started_ns
             <<",\"finished_ns\":"<<timing->finished_ns<<",\"cpu_ns\":"<<timing->cpu_ns
             <<",\"voluntary_switches\":"<<timing->voluntary_switches
             <<",\"involuntary_switches\":"<<timing->involuntary_switches;
    if(timing->runqueue_ns)std::cout<<",\"runqueue_ns\":"<<*timing->runqueue_ns;
    std::cout<<'}';
}
#endif
std::istream& operator>>(std::istream& in,LocalizationStamp& s) {
    return in>>s.epoch>>s.clock>>s.frame>>s.source_ns;
}
std::istream& operator>>(std::istream& in,MetricPoint& p) {return in>>p.x>>p.y;}
std::istream& operator>>(std::istream& in,LocalizationSnapshot& p) {
    unsigned status=0,reason=0;
    in>>p.stamp>>status>>reason>>p.imu_ns>>p.gnss_ns>>p.wheel_ns;
    p.status=static_cast<LocalizationStatus>(status);p.reason=static_cast<LocalizationReason>(reason);
    for(auto& v:p.state)in>>v;
    in>>p.yaw_rate_rad_s;
    for(auto& row:p.covariance)for(auto& v:row)in>>v;
    return in;
}
std::istream& operator>>(std::istream& in,AvailableForce& f) {
    unsigned profile=0;
    in>>f.epoch>>f.sequence>>f.source_ns>>f.expires_ns>>f.propulsion_n>>f.braking_n
      >>f.road_load_min_n>>f.road_load_max_n>>profile;
    f.profile=static_cast<ForceProfile>(profile);
    return in;
}
std::istream& operator>>(std::istream& in,MetricScene& s) {
    auto& p=s.pair;
    auto& c=s.corridor;
    unsigned status=0,reason=0,corridor=0;
    double first=-1;
    in>>s.capture>>p.episode>>p.ego>>p.rgb_sensor>>p.depth_sensor
      >>s.admitted_ns>>s.expires_ns>>s.rgb_received_wall_ns>>s.depth_received_wall_ns
      >>s.revision>>status>>reason>>corridor>>c.near_blind_m>>c.clear_to_m>>c.far_limit_m>>c.half_width_m
      >>c.supported_ground_cells>>c.total_ground_cells>>first>>s.count;
    if(s.count>s.tracks.size())throw std::runtime_error("metric track count");
    s.status=static_cast<MetricStatus>(status);s.reason=static_cast<MetricReason>(reason);
    c.status=static_cast<CorridorStatus>(corridor);
    if(first>=0)c.first_obstacle_m=first;
    for(std::size_t i=0;i<s.count;++i) {
        auto& t=s.tracks[i];
        auto& box=t.image_box;
        in>>t.track_id>>t.frame>>t.source_ns>>t.expires_ns>>status>>reason>>t.class_id>>t.observations
          >>t.confidence>>box.x1>>box.y1>>box.x2>>box.y2>>t.surface_world_m>>t.velocity_world_mps
          >>t.sigma_position_m>>t.sigma_velocity_mps>>t.half_length_m>>t.half_width_m>>t.unknown_speed_bound_mps;
        t.status=static_cast<TrackStatus>(status);t.reason=static_cast<TrackReason>(reason);
    }
    return in;
}
}
int main(int argc,char** argv) {
    try {
        const bool measure=argc==4 && std::string(argv[3])=="--timing";
        if(measure)--argc;
#ifdef STRATADRIVE_LEARNED_PLANNER_ORT
        if(argc!=3 && argc!=5)throw std::runtime_error("classical replay ROUTE SPEED_CAP [LEARNED_MANIFEST MODE]");
#else
        if(argc!=3)throw std::runtime_error("classical replay ROUTE SPEED_CAP");
#endif
        std::ifstream file(argv[1]);
        std::string line;
        if(!std::getline(file,line))throw std::runtime_error("classical route");
        const bool straight20=argc==3 && (line=="PROFILE M14-1-S01" || line=="PROFILE M14-1-S01-CAR" ||
                                        line=="PROFILE M14-1-S01-CROSSING" || line=="PROFILE M14-1-S01-FOLLOW" ||
                                        line=="PROFILE M14-1-S01-BRAKING");
        const bool flat60=argc==3 && line=="PROFILE M14-3-FLAT";
        const bool bend40=argc==3 && line=="PROFILE M14-2-S01-BEND";
        const bool straight40=argc==3 && (bend40 || line=="PROFILE M14-2-S01" || line=="PROFILE M14-2-S01-CAR" ||
            line=="PROFILE M14-2-S01-BRAKING");
        const bool curve=argc==3 && line=="PROFILE M14-1-S02";
        if(!straight20 && !straight40 && !flat60 && !curve && line!="PROFILE M11-3")throw std::runtime_error("classical route");
        std::vector<RoutePoint> points;
        RoutePoint point;
        while(file>>point.x_m>>point.y_m)points.push_back(point);
        PlannerRouteConfig config;
        if(flat60)config.revision=PlannerRouteConfig::kFlat60Revision;
        else if(straight40)config.revision=bend40?PlannerRouteConfig::kBend40Revision:PlannerRouteConfig::kStraight40Revision;
        if(curve)config.revision=PlannerRouteConfig::kCurveRevision;
        if(straight20)config.revision=PlannerRouteConfig::kStraight20Revision;
        config.speed_cap_mps=std::stod(argv[2]);config.mass_kg=1696;config.closed_fixture_near_field=true;
        const PlanningRoute route(points,config);
        const ClassicalPlanner planner(route);
        const MetricWorldModel world({},flat60?MetricCorridorProfile::Flat120Probe:
            straight40?MetricCorridorProfile::LongStraightFixture:
            straight20?MetricCorridorProfile::WideStraightFixture:
            curve?MetricCorridorProfile::WideFlatFixture:MetricCorridorProfile::Standard);
        if(measure && !config.m14_fixture())throw std::runtime_error("M14 timing replay only");
        const auto* active_setting=std::getenv("STRATADRIVE_M13_WALL_ACTIVE");
        const auto active=active_setting?std::string(active_setting):"";
        if(flat60 && !active.empty())throw std::runtime_error("flat road functional only");
        const bool reactive=active=="classical";
        const auto minimum_release=reactive?30'000'000ULL:0ULL;
        PlanGate gate(route,!active.empty(),active=="learned"?kInterleavedPeriodNs:minimum_release);
        const auto* cruise_setting=std::getenv("STRATADRIVE_M13_REPLAY_CRUISE_MPS");
        const double cruise=cruise_setting?std::stod(cruise_setting):0.;
        if(config.m14_fixture() && (!active.empty() || cruise_setting))throw std::runtime_error("local Classical replay only");
        if(!std::isfinite(cruise) || cruise<0 || cruise>config.speed_cap_mps)
            throw std::runtime_error("cruise reference outside route cap");
#ifdef STRATADRIVE_LEARNED_PLANNER_ORT
        // Learned input still runs on the original 50 ms grid. The decision
        // can use the first completed, checked result inside that same slot.
        const bool fixed_live=active=="learned";
        PlanSupervisor replay_supervisor(route,!active.empty(),minimum_release,
            fixed_live?PlanDecision::InterleavedWall:PlanDecision::AtDeadline);
        const bool live=std::getenv("STRATADRIVE_LIVE_PLAN_SLOT")!=nullptr;
        const auto* early_setting=std::getenv("STRATADRIVE_M13_EARLY_REFERENCE");
        const bool early_reference=!active.empty() && early_setting && std::string(early_setting)=="1";
        if(!active.empty() && (!live || (active!="classical" && active!="learned") || argc!=5))
            throw std::runtime_error("Active planner requires the live planning fixture");
        using Clock=std::chrono::steady_clock;
        const auto wall=[](){return static_cast<std::uint64_t>(
            std::chrono::duration_cast<std::chrono::nanoseconds>(Clock::now().time_since_epoch()).count());};
        bool activated=false;
        std::optional<SampledPose> previous_sample;
        std::uint64_t last_discarded=0;
        const auto* timeout_setting=std::getenv("STRATADRIVE_M13_MOVING_TIMEOUT");
        bool inject_once=fixed_live && timeout_setting && std::string(timeout_setting)=="1";
        const bool profile_following=std::getenv("STRATADRIVE_REPLAY_PROFILE_FOLLOWING")!=nullptr;
        std::unique_ptr<LearnedShadow> shadow;
        std::string fault;
        if(argc==5) {
            fault=argv[4];
            const std::array<std::string,6> modes{"nominal","timeout","late","stale","epoch","clock"};
            if(std::find(modes.begin(),modes.end(),fault)==modes.end())throw std::runtime_error("learned replay mode");
            const bool split=fixed_live && std::getenv("STRATADRIVE_M13_WORKER_CPU");
            if(split)pin_live_thread("STRATADRIVE_M13_WORKER_CPU");
            shadow=std::make_unique<LearnedShadow>(argv[3],route,world,
                fault=="timeout"?std::chrono::milliseconds(0):std::chrono::milliseconds(10),
                fixed_live?LearnedSchedule::InterleavedWall:LearnedSchedule::Original);
            if(split)pin_live_thread("STRATADRIVE_M13_LEARNED_CPU");
            if(!shadow->wait_until_loaded(std::chrono::seconds(30)))
                throw std::runtime_error("learned replay loading deadline");
        }
#endif
        using Timer=std::chrono::steady_clock;
        const auto stamp=[measure]{return measure?Timer::now():Timer::time_point{};};
        const auto ns=[](auto d){return std::chrono::duration_cast<std::chrono::nanoseconds>(d).count();};
        if(measure)std::cerr<<"release_ns,inputs,candidate,reason,plan_ns,gate_ns\n";
        std::uint64_t seq=0;
        std::cout<<std::setprecision(17);
        while(std::getline(std::cin,line)) {
#ifdef STRATADRIVE_LEARNED_PLANNER_ORT
            const auto input_received=live && reactive?wall():0;
#endif
            std::istringstream in(line);
            ClassicalAudit audit;
            unsigned flags=0;
            in>>audit.release_ns>>flags;
            if(flags&1)in>>audit.pose.emplace();
            if(flags&2)in>>audit.capture_pose.emplace();
            if(flags&4)in>>audit.force.emplace();
            if(flags&8)in>>audit.scene.emplace();
#ifdef STRATADRIVE_LEARNED_PLANNER_ORT
            std::optional<LocalizationImu> imu;
            std::uint64_t prior_expiry=0,controller_sequence=0,controller_model=0,request_expiry=0;
            std::uint64_t dispatched_classical=0;
            if(shadow) {
                unsigned has_imu=0;
                in>>has_imu;
                if(has_imu)in>>imu.emplace().stamp>>imu->ax_mps2;
                if(fixed_live)in>>prior_expiry>>controller_sequence>>controller_model>>request_expiry>>dispatched_classical;
            }
#endif
            std::string extra;
            if(!in || in>>extra)throw std::runtime_error("classical replay input");
            std::optional<ValidatedPlan> classic;
            Timer::time_point begin{},planned{},checked{};
            if(flags==15) {
                const PlanningInput data{audit.release_ns,*audit.pose,*audit.scene,*audit.capture_pose,*audit.force};
                begin=stamp();
                audit.candidate=planner.plan(data,world,++seq,audit.limits);
                planned=stamp();
                audit.reason=audit.limits.reason;
                if(audit.candidate) {
                    classic=gate.evaluate(*audit.candidate,data,world,audit.reason);
                    checked=stamp();
                } else checked=planned;
                for(std::size_t i=0;i<audit.scene->count;++i)
                    audit.relative[i]=world.relative(*audit.scene,audit.scene->tracks[i],*audit.pose,audit.release_ns,true);
            }
            if(measure)std::cerr<<audit.release_ns<<','<<flags<<','<<bool(audit.candidate)<<','
                <<unsigned(audit.reason)<<','<<ns(planned-begin)<<','<<ns(checked-planned)<<'\n';
#ifdef STRATADRIVE_LEARNED_PLANNER_ORT
            if(shadow) {
                auto* pose=audit.pose?&*audit.pose:nullptr;
                auto* scene=audit.scene?&*audit.scene:nullptr;
                auto* force=audit.force?&*audit.force:nullptr;
                const auto classical_ready=live?wall():audit.release_ns+kPlanSlotNs;
                const bool inject=inject_once && flags==15 && imu && pose->valid_at(audit.release_ns) &&
                    pose->state[3]>.2 && replay_supervisor.authority()==PlanAuthority::Learned &&
                    prior_expiry>audit.release_ns+kPlanSlotNs;
                if(inject)inject_once=false;
                // A Plant receipt can straddle two releases. Only an identical
                // sample from the preceding release can leave one phase empty.
                // Keep the duplicate rejected by the gate. Never copy a GRU row.
                const bool repeated=fixed_live && previous_sample && imu && audit.candidate &&
                    !classic && audit.reason==PlanReason::Identity && previous_sample->unchanged(*pose,*imu);
                // A stale, identical pose cannot be fed to the model. Leave
                // just its phase empty. This never authorizes a monitor pass
                // or changes the live validity checks below.
                const bool expired_repeat=fixed_live && previous_sample && flags==15 && imu &&
                    replay_supervisor.authority()==PlanAuthority::Learned &&
                    !classic && audit.reason==PlanReason::Input &&
                    previous_sample->expired_repeat(audit.release_ns,*pose,*imu,*scene);
                previous_sample.reset();
                const bool monitor=fixed_live && !inject && (classic || repeated) &&
                    !audit.candidate->normal_stop && imu && replay_supervisor.monitor(audit.release_ns,
                        {classical_ready,*pose,*scene,*audit.capture_pose,*force},world,prior_expiry,
                        controller_sequence,controller_model,request_expiry,repeated,dispatched_classical);
                const bool empty_phase=monitor && repeated;
                shadow->release(audit.release_ns,(empty_phase || expired_repeat)?nullptr:pose,scene,audit.capture_pose?&*audit.capture_pose:nullptr,
                    force,imu?&*imu:nullptr,(reactive || inject)?LearnedTestFault::Timeout:LearnedTestFault::None,
                    prior_expiry,monitor);
                const auto released=fixed_live ? wall() : 0;
                if(pose && fault=="epoch")++pose->stamp.epoch;
                if(pose && fault=="clock")++pose->stamp.clock;
                if(scene && fault=="stale")scene->expires_ns=audit.release_ns+kPlanSlotNs;
                const auto scheduled=audit.release_ns+kPlanSlotNs;
                const auto deadline=Clock::time_point(std::chrono::nanoseconds(scheduled));
                const auto finish_learned=[&] {
                    shadow->admit(fixed_live?wall():scheduled+(fault=="late"),pose,scene,force,profile_following);
                    return live?wall():scheduled;
                };
                // The single learned-admission worker owns the shadow until its future is joined.
                // A pending learned result cannot hold a ready Classical candidate past its slot.
                std::future<std::uint64_t> pending;
                std::uint64_t learned_ready=0;
                if(live && flags==15 && active.empty()) {
                    pending=std::async(std::launch::async,finish_learned);
                    if(pending.wait_until(deadline)==std::future_status::ready)learned_ready=pending.get();
                } else learned_ready=finish_learned();
                if(live && active.empty())std::this_thread::sleep_until(deadline);
                const auto decision=live?wall():scheduled;
                const PlanSupervisor* selection=nullptr;
                const ValidatedPlan* selected=nullptr;
                auto prepared=classical_ready;
                bool observed_duplicate=false;
                if(profile_following && fault=="nominal") {
                    const bool common_ready=flags==15 && (
                        active.empty() || (pose->valid_at(decision) &&
                        scene->status!=MetricStatus::Unavailable && scene->expires_ns>decision &&
                        scene->expires_ns-decision>=kPlanSlotNs && force->expires_ns>decision));
                    if(monitor && common_ready && shadow->audit()->status==LearnedStatus::Sampled) {
                        // No reference is exported. Central still polls the original expiry.
                        previous_sample=SampledPose{*pose,*imu,scene->pair,scene->capture,audit.release_ns};
                    } else if(empty_phase && common_ready && decision<=scheduled &&
                              shadow->audit()->status==LearnedStatus::Input) {
                        observed_duplicate=true;
                    } else if(common_ready) {
                        activated=true;
                        if(classical_ready>scheduled)classic.reset();
                        const bool learned_on_time=learned_ready && learned_ready<=scheduled;
                        replay_supervisor.admit(audit.release_ns,active.empty()?scheduled:decision,std::move(classic),
                            learned_on_time && active!="classical"?shadow->approved():std::nullopt);
                        selected=replay_supervisor.select({decision,*pose,*scene,*audit.capture_pose,*force},world);
                        selection=&replay_supervisor;
                        const bool learned_selected=selection->authority()==PlanAuthority::Learned;
                        if(learned_selected)prepared=learned_ready;
                        if(fixed_live && selected && imu && !selected->candidate().normal_stop &&
                           (learned_selected ? selected->candidate().expires_ns>prior_expiry :
                            selection->recovery_count()>0))
                            previous_sample=SampledPose{*pose,*imu,scene->pair,scene->capture,audit.release_ns};
                    } else if(live && activated &&
                              (active.empty() || (pose && pose->status!=LocalizationStatus::Valid) ||
                               (scene && scene->status==MetricStatus::Unavailable))) {
                        replay_supervisor.protect(PlanReason::Input);
                        selection=&replay_supervisor;
                    }
                }
                if(pending.valid())learned_ready=pending.get();
                const auto& result=shadow->audit();
                if(!result)throw std::runtime_error("missing learned replay result");
                if(live) {
                    // Send the original validated reference before rendering the full
                    // diagnostic payload. Keep the same bytes in the complete audit.
                    std::ostringstream reference;
                    reference<<std::setprecision(17);
                    if(!active.empty() && selected && !selected->candidate().normal_stop) {
                        const auto& p=selected->candidate();
                        const auto goal=selected->goal_world();
                        const PlanningInput input{decision,*pose,*scene,*audit.capture_pose,*force};
                        const auto limits=route.limits(input,world);
                        reference<<",\"active_reference\":["<<p.anchor.epoch<<','<<p.anchor.frame
                            <<','<<p.anchor.source_ns<<','<<p.release_ns<<','<<p.expires_ns<<','<<decision
                            <<','<<p.sequence<<','<<p.model_revision<<','<<p.capture.source_ns<<','<<scene->expires_ns
                            <<','<<p.force_source_ns<<','<<p.anchor_state[0]<<','<<p.anchor_state[1]<<','<<p.anchor_state[2]
                            <<','<<goal.x_m<<','<<goal.y_m
                            <<','<<selected->tracking_speed_at(decision,config.speed_cap_mps,limits)
                            <<','<<selected->limits().deceleration_mps2<<']';
                    } else if(!active.empty() && selected) {
                        reference<<",\"active_stop\":true";
                    }
                    if(early_reference && selected && !selected->candidate().normal_stop) {
                        std::cout<<"{\"dispatch\":true,\"release_ns\":"<<audit.release_ns
                                 <<",\"scheduled_ns\":"<<scheduled<<",\"prepared_ns\":"<<prepared
                                 <<",\"decision_ns\":"<<decision<<reference.str()<<"}\n"<<std::flush;
                    }
                    std::ostringstream trace;
                    trace<<std::setprecision(17);
                    // The live receiver records inputs directly from its frozen
                    // request. Do not echo the full feature and input tensors
                    // back across the pipe where they would only be discarded.
                    learned_trace(trace,*result,selection,!fixed_live);
                    auto record=trace.str();
                    record.pop_back();
                    std::cout<<record<<",\"prepared_ns\":"<<prepared
                             <<",\"classical_prepared_ns\":"<<classical_ready
                             <<",\"learned_prepared_ns\":"<<learned_ready
                             <<",\"decision_ns\":"<<decision;
                    if(fixed_live) {
                        std::cout<<",\"decision_period_ns\":"<<kInterleavedPeriodNs
                                 <<",\"release_return_ns\":"<<released;
                        if(result->skipped_submit_ns)
                            std::cout<<",\"skipped_submit_ns\":"<<*result->skipped_submit_ns;
                        if(result->submitted_ns)
                            std::cout<<",\"submitted_ns\":"<<*result->submitted_ns;
                        worker_trace(result->worker_timing);
                        // Not collected by the original admission. Only the audit
                        // carries this timing, never the current dispatch or model output.
                        const auto& item=shadow->discarded_completion();
                        if(item && item->sequence>last_discarded) {
                            last_discarded=item->sequence;
                            std::cout<<",\"discarded_completion\":{\"sequence\":"<<item->sequence
                                     <<",\"wall_ns\":"<<item->wall_ns
                                     <<",\"enqueue_to_finish_ns\":"<<item->enqueue_to_finish_ns
                                     <<",\"inference_status\":"<<unsigned(item->inference_status);
                            worker_trace(item->worker_timing);
                            std::cout<<'}';
                        }
                    }
                    if(monitor && result->status==LearnedStatus::Sampled)
                        std::cout<<",\"history_only\":true";
                    if(expired_repeat)std::cout<<",\"expired_repeat\":true";
                    if(observed_duplicate)std::cout<<",\"empty_phase\":true";
                    if(inject)std::cout<<",\"moving_timeout\":true";
                    if(reactive)std::cout<<",\"classical_input_ns\":"<<input_received;
                    if(!active.empty()) {
                        std::cout<<",\"classical_audit\":";
                        if(fixed_live) {
                            std::cout<<"{\"reason\":"<<unsigned(audit.reason);
                            classical_candidate_trace(std::cout,audit);
                            std::cout<<'}';
                        } else classical_trace(std::cout,audit);
                    }
                    std::cout<<reference.str();
                    std::cout<<'}';
                } else learned_trace(std::cout,*result,selection);
            } else
#endif
            if(cruise_setting && classic) {
                std::ostringstream record;
                record<<std::setprecision(17);
                classical_trace(record,audit);
                auto text=record.str();
                text.pop_back();
                std::cout<<text<<",\"tracking_speed_mps\":"
                    <<classic->tracking_speed_at(audit.release_ns,cruise,audit.limits)<<'}';
            } else classical_trace(std::cout,audit);
            std::cout<<'\n';
        }
        return 0;
    } catch(const std::exception& e) {
        std::cerr<<e.what()<<'\n';
        return 1;
    }
}
