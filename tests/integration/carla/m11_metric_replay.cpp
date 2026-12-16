#include "metric_world_model.hpp"
#include "m7_1f/classical_trace.hpp"
#include "m7_1f/localization_trace.hpp"

#include "m7_1f/metric_trace.hpp"
#include <array>
#include <charconv>
#include <chrono>
#include <cstring>
#include <iomanip>
#include <iostream>
#include <sstream>
#include <stdexcept>
#include <string>
#include <vector>
#ifdef __linux__
#include <fcntl.h>
#include <sys/mman.h>
#include <sys/stat.h>
#endif

using namespace stratadrive::central;
namespace {

void check(bool ok,const char* reason) {
    if(!ok)throw std::runtime_error(reason);
}

// The pipe orders each completed write before PAIR, and the verdict before
// reuse. Only the fixed-size 960 shadow transport may use a shared slot.
class DepthBuffer {
    using Stamp=std::array<std::uint64_t,4>;
    std::vector<std::uint8_t> pixels_;
    const std::uint8_t* slot_{};
    std::size_t size_;
public:
    DepthBuffer(std::size_t size,const char* descriptor):size_(size) {
        if(!descriptor) {
            pixels_.resize(size);
            return;
        }
#ifdef __linux__
        int fd=-1;
        const auto end=descriptor+std::strlen(descriptor);
        const auto parsed=std::from_chars(descriptor,end,fd);
        struct stat info{};
        const auto bytes=size+sizeof(Stamp);
        check(parsed.ec==std::errc{} && parsed.ptr==end && fd>2 && fstat(fd,&info)==0 &&
              S_ISREG(info.st_mode) && info.st_size==static_cast<off_t>(bytes),"depth descriptor or size");
        const int seals=fcntl(fd,F_GET_SEALS);
        check(seals>=0 && (seals&F_SEAL_SHRINK) && (seals&F_SEAL_GROW),"unsealed depth buffer");
        auto* address=mmap(nullptr,bytes,PROT_READ,MAP_SHARED,fd,0);
        check(address!=MAP_FAILED,"depth mapping");
        slot_=static_cast<const std::uint8_t*>(address);
#else
        throw std::runtime_error("shared depth requires Linux");
#endif
    }
    DepthBuffer(const DepthBuffer&)=delete;
    DepthBuffer& operator=(const DepthBuffer&)=delete;
    ~DepthBuffer() {
#ifdef __linux__
        if(slot_)munmap(const_cast<std::uint8_t*>(slot_),size_+sizeof(Stamp));
#endif
    }
    void read(DepthObservation& depth) {
        if(slot_) {
            Stamp stamp{};
            std::memcpy(stamp.data(),slot_,sizeof(stamp));
            check(stamp==Stamp{depth.stamp.epoch,depth.stamp.clock,depth.stamp.frame,depth.stamp.source_ns},
                  "shared depth exposure identity");
            depth.bgra=slot_+sizeof(Stamp);
        } else {
            check(bool(std::cin.read(reinterpret_cast<char*>(pixels_.data()),std::streamsize(size_))) &&
                  std::cin.get()=='\n',"depth image bytes");
            depth.bgra=pixels_.data();
        }
        depth.bytes=size_;
    }
};

void point(MetricPoint p) {std::cout<<'['<<p.x<<','<<p.y<<']';}
void localization_state(const LocalizationSnapshot* snapshot) {
    if(!snapshot) {std::cout<<"null";return;}
    std::cout<<'[';
    for(std::size_t i=0;i<snapshot->state.size();++i) {
        if(i)std::cout<<',';
        std::cout<<snapshot->state[i];
    }
    std::cout<<']';
}
void track_output(const MetricTrack& track,const std::optional<MetricRelativeTrack>& latest) {
    std::cout<<"{\"id\":"<<track.track_id<<",\"frame\":"<<track.frame<<",\"source_ns\":"<<track.source_ns
        <<",\"expires_ns\":"<<track.expires_ns<<",\"class_id\":"<<track.class_id<<",\"confidence\":"<<track.confidence
        <<",\"range_m\":"<<track.range_m<<",\"status\":"<<unsigned(track.status)<<",\"reason\":"<<unsigned(track.reason)
        <<",\"observations\":"<<track.observations<<",\"box\":["<<track.image_box.x1<<','<<track.image_box.y1
        <<','<<track.image_box.x2<<','<<track.image_box.y2<<"],\"world_m\":";
    point(track.surface_world_m);std::cout<<",\"ego_m\":";point(track.surface_ego_m);
    std::cout<<",\"world_velocity\":";point(track.velocity_world_mps);
    std::cout<<",\"relative_velocity\":";point(track.velocity_relative_mps);
    std::cout<<",\"sigma_position_m\":";point(track.sigma_position_m);
    std::cout<<",\"sigma_velocity_mps\":";point(track.sigma_velocity_mps);
    std::cout<<",\"extent\":["<<track.half_length_m<<','<<track.half_width_m<<','<<track.unknown_speed_bound_mps<<']';
    std::cout<<",\"latest\":";
    if(latest) {
        std::cout<<"{\"ego_m\":";point(latest->surface_ego_m);
        std::cout<<",\"relative_velocity\":";
        if(latest->velocity_relative_mps)point(*latest->velocity_relative_mps);else std::cout<<"null";
        std::cout<<",\"sigma_position_m\":";point(latest->sigma_position_m);
        std::cout<<",\"predicted\":"<<(latest->predicted?"true":"false")
            <<",\"source_ns\":"<<latest->source_ns<<",\"expires_ns\":"<<latest->expires_ns<<'}';
    } else std::cout<<"null";
    std::cout<<'}';
}
void emit(const MetricWorldModel& model,const Localization& loc,const LocalizationSnapshot& current,
          std::uint64_t now,bool accepted) {
    const auto scene=model.snapshot(now);
    const auto& corridor=scene.corridor;
    std::cout<<"{\"accepted\":"<<(accepted?"true":"false")
        <<",\"now_ns\":"<<now<<",\"frame\":"<<scene.capture.frame
        <<",\"source_ns\":"<<scene.capture.source_ns<<",\"admitted_ns\":"<<scene.admitted_ns<<",\"expires_ns\":"<<scene.expires_ns
        <<",\"status\":"<<unsigned(scene.status)<<",\"reason\":"<<unsigned(scene.reason)
        <<",\"detector_empty\":"<<(scene.detector_empty?"true":"false")<<",\"capture_state\":";
    localization_state(loc.at_frame(scene.capture.frame,scene.capture.source_ns));
    std::cout<<",\"corridor\":{\"status\":"<<unsigned(corridor.status)
        <<",\"blind_to_m\":"<<corridor.near_blind_m<<",\"clear_to_m\":"<<corridor.clear_to_m
        <<",\"far_limit_m\":"<<corridor.far_limit_m<<",\"half_width_m\":"<<corridor.half_width_m
        <<",\"ground_cells\":"<<corridor.supported_ground_cells<<",\"total_cells\":"<<corridor.total_ground_cells
        <<",\"first_obstacle_m\":";
    if(corridor.first_obstacle_m)std::cout<<*corridor.first_obstacle_m;else std::cout<<"null";
    std::cout<<"},\"tracks\":[";
    for(std::size_t i=0;i<scene.count;++i) {
        if(i)std::cout<<',';
        const auto& track=scene.tracks[i];
        track_output(track,model.relative(scene,track,current,now,true));
    }
    std::cout<<"]}"<<std::endl;
}
} // namespace

int main(int argc,char** argv) {
    try {
        const bool straight20=argc==2 && std::string(argv[1])=="--s01";
        const bool probe120=argc==2 && std::string(argv[1])=="--flat120";
        const bool long80=argc==2 && std::string(argv[1])=="--long80";
        const bool timing=straight20 || long80 || probe120 || (argc==2 && std::string(argv[1])=="--timing");
        const bool mapped=argc==4 && std::string(argv[2])=="--depth-fd";
        const bool nano=(argc==2 || mapped) && std::string(argv[1])=="--nano960-shadow";
        check(argc==1 || timing || nano,"metric replay options");
        const auto profile=nano?MetricCameraProfile::Nano960Shadow:MetricCameraProfile::Reference2k;
        const auto camera=camera_contract(profile);
        std::string line,op,extra;
        check(bool(std::getline(std::cin,line)),"metric replay INIT");
        std::istringstream init(line);
        Native2kSession session;
        MetricPairIdentity pair;
        LocalizationConfig config{};
        check(bool(init>>op>>session.epoch>>session.source_clock>>session.source_enable_ns>>
            session.wall_clock>>session.wall_enable_ns>>pair.episode>>pair.ego>>pair.rgb_sensor>>pair.depth_sensor>>
            config.initial_yaw_rad>>config.antenna_x_m) && op=="INIT" && !(init>>extra),"metric replay INIT fields");

        config.compensate_braking_slip=probe120 || long80;
        config.carla_flat60=probe120;
        Localization loc(config);
        const auto corridor=probe120?MetricCorridorProfile::Flat120Probe:
            long80?MetricCorridorProfile::LongStraightFixture:
            straight20?MetricCorridorProfile::WideStraightFixture:MetricCorridorProfile::Standard;
        MetricWorldModel world(metric_calibration(profile),corridor,profile);
        check(loc.start_session(session.epoch,session.source_clock,session.source_enable_ns) &&
            world.start_session(session,pair),"metric session start");
        LocalizationSnapshot current;
        DepthBuffer pixels(std::size_t(camera.width)*camera.height*4,mapped?argv[3]:nullptr);
        std::cout<<std::setprecision(17);
        while(std::getline(std::cin,line)) {
            if(line.rfind("LOC ",0)==0) {
                current=loc.step(stratadrive::m7_functional::localization_input(line,true,probe120));
                continue;
            }
            if(nano && line.rfind("PLAN ",0)==0) {
                std::istringstream request(line);
                stratadrive::m7_functional::ClassicalAudit audit;
                check(bool(request>>op>>audit.release_ns) && !(request>>extra) &&
                      audit.release_ns>=current.stamp.source_ns,"planner release time");
                if(current.valid_at(audit.release_ns))audit.pose=current;
                const auto scene=world.snapshot(audit.release_ns);
                if(scene.status!=MetricStatus::Unavailable) {
                    audit.scene=scene;
                    if(const auto* capture=loc.at_frame(scene.capture.frame,scene.capture.source_ns))
                        audit.capture_pose=*capture;
                }
                stratadrive::m7_functional::classical_trace(std::cout,audit);
                std::cout<<std::endl;
                continue;
            }
            std::istringstream input(line);
            Native2kNow now{};
            check(bool(input>>op>>now.source_ns>>now.wall_ns>>now.state_received_wall_ns),"barrier timestamps");
            if(op=="MISS") {
                check(!(input>>extra),"MISS fields");
                world.missing(now);
                emit(world,loc,current,now.source_ns,false);
                continue;
            }
            auto pair=stratadrive::m7_functional::metric_input(line);
            pair.rgb.width=pair.depth.width=camera.width;
            pair.rgb.height=pair.depth.height=camera.height;
            pair.rgb.candidate=camera.candidate;
            pixels.read(pair.depth);
            const auto started=std::chrono::steady_clock::now();
            const auto accepted=world.ingest(pair.rgb,pair.rgb_pair,pair.depth,pair.now,loc);
            if(timing)
                std::cerr<<std::chrono::duration_cast<std::chrono::nanoseconds>(
                    std::chrono::steady_clock::now()-started).count()<<'\n';
            emit(world,loc,current,now.source_ns,accepted);
        }
        return 0;
    } catch(const std::exception& error) {
        std::cerr<<error.what()<<'\n';
        return 1;
    }
}
