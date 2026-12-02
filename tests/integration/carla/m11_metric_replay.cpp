#include "metric_world_model.hpp"
#include "m7_1f/localization_trace.hpp"

#include <charconv>
#include <chrono>
#include <iomanip>
#include <iostream>
#include <sstream>
#include <stdexcept>
#include <string>
#include <vector>

using namespace stratadrive::central;
namespace {

void check(bool ok,const char* reason) {
    if(!ok)throw std::runtime_error(reason);
}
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
void digest(Native2kFrame& rgb,const std::string& hash) {
    check(hash.size()==2*rgb.model_hash.size(),"RGB model hash length");
    for(std::size_t i=0;i<rgb.model_hash.size();++i) {
        unsigned value=0;
        const auto* begin=hash.data()+i*2;
        const auto result=std::from_chars(begin,begin+2,value,16);
        check(result.ec==std::errc{} && result.ptr==begin+2,"RGB model hash format");
        rgb.model_hash[i]=std::uint8_t(value);
    }
}
} // namespace

int main(int argc,char** argv) {
    try {
        const bool timing=argc==2 && std::string(argv[1])=="--timing";
        check(argc==1 || timing,"metric replay options");
        std::string line,op,extra;
        check(bool(std::getline(std::cin,line)),"metric replay INIT");
        std::istringstream init(line);
        Native2kSession session;
        MetricPairIdentity pair;
        LocalizationConfig config{};
        check(bool(init>>op>>session.epoch>>session.source_clock>>session.source_enable_ns>>
            session.wall_clock>>session.wall_enable_ns>>pair.episode>>pair.ego>>pair.rgb_sensor>>pair.depth_sensor>>
            config.initial_yaw_rad>>config.antenna_x_m) && op=="INIT" && !(init>>extra),"metric replay INIT fields");

        Localization loc(config);
        MetricWorldModel world;
        check(loc.start_session(session.epoch,session.source_clock,session.source_enable_ns) &&
            world.start_session(session,pair),"metric session start");
        LocalizationSnapshot current;
        std::vector<std::uint8_t> pixels(std::size_t(kNative2kWidth)*kNative2kHeight*4);
        std::cout<<std::setprecision(17);
        while(std::getline(std::cin,line)) {
            if(line.rfind("LOC ",0)==0) {
                current=loc.step(stratadrive::m7_functional::localization_input(line,true));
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
            Native2kFrame rgb;
            MetricPairIdentity rgb_pair,depth_pair;
            DepthObservation depth;
            std::string hash;
            check(op=="PAIR" && bool(input>>rgb.epoch>>rgb.source_clock>>rgb.wall_clock>>rgb.frame>>rgb.source_ns>>
                rgb.received_wall_ns>>rgb.calibration_revision>>rgb_pair.episode>>rgb_pair.ego>>rgb_pair.rgb_sensor>>
                rgb_pair.depth_sensor>>depth.stamp.epoch>>depth.stamp.clock>>depth.stamp.frame>>depth.stamp.source_ns>>
                depth.received_wall_ns>>depth.revision>>depth_pair.episode>>depth_pair.ego>>depth_pair.rgb_sensor>>
                depth_pair.depth_sensor>>hash>>rgb.count) && rgb.count<=rgb.detections.size(),"metric pair fields");
            digest(rgb,hash);
            for(std::size_t i=0;i<rgb.count;++i) {
                auto& d=rgb.detections[i];
                check(bool(input>>d.class_id>>d.score>>d.x1>>d.y1>>d.x2>>d.y2),"detection fields");
            }
            check(!(input>>extra),"extra metric input fields");
            check(bool(std::cin.read(reinterpret_cast<char*>(pixels.data()),std::streamsize(pixels.size()))) &&
                std::cin.get()=='\n',"depth image bytes");
            rgb.valid=true;
            rgb.expires_ns=rgb.source_ns+kFunctionalSceneLifetimeNs;
            rgb.wall_expires_ns=rgb.received_wall_ns+kPerceptionLifetimeNs;
            depth.pair=depth_pair;depth.bgra=pixels.data();depth.bytes=pixels.size();
            depth.width=kNative2kWidth;depth.height=kNative2kHeight;
            const auto started=std::chrono::steady_clock::now();
            const auto accepted=world.ingest(rgb,rgb_pair,depth,now,loc);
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
