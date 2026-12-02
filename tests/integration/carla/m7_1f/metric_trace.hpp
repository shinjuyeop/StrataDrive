#pragma once
#include "metric_world_model.hpp"
#include <charconv>
#include <sstream>
#include <stdexcept>
#include <string>

namespace stratadrive::m7_functional {
struct MetricInput {
    central::Native2kFrame rgb;
    central::MetricPairIdentity rgb_pair;
    central::DepthObservation depth;
    central::Native2kNow now;
};
inline MetricInput metric_input(const std::string& line) {
    const auto check=[](bool ok,const char* message){if(!ok)throw std::runtime_error(message);};
    const auto digest=[&](central::Native2kFrame& rgb,const std::string& hash) {
        check(hash.size()==2*rgb.model_hash.size(),"RGB model hash length");
        for(std::size_t i=0;i<rgb.model_hash.size();++i) {
            unsigned value=0;
            const auto* begin=hash.data()+i*2;
            const auto result=std::from_chars(begin,begin+2,value,16);
            check(result.ec==std::errc{} && result.ptr==begin+2,"RGB model hash format");
            rgb.model_hash[i]=std::uint8_t(value);
        }
    };
    using namespace central;
    MetricInput pair;
    std::string op,extra;
    std::istringstream input(line);
    auto& [rgb,rgb_pair,depth,now]=pair;
    check(bool(input>>op>>now.source_ns>>now.wall_ns>>now.state_received_wall_ns),"metric barrier timestamps");
    MetricPairIdentity depth_pair;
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
    rgb.valid=true;
    rgb.expires_ns=rgb.source_ns+kFunctionalSceneLifetimeNs;
    rgb.wall_expires_ns=rgb.received_wall_ns+kPerceptionLifetimeNs;
    depth.pair=depth_pair;depth.width=kNative2kWidth;depth.height=kNative2kHeight;
    return pair;
}
} // namespace stratadrive::m7_functional
