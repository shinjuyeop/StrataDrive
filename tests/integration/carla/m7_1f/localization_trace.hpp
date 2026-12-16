#pragma once
#include "localization.hpp"
#include <sstream>
#include <stdexcept>
#include <string>

namespace stratadrive::m7_functional {
inline stratadrive::central::LocalizationFrame localization_input(const std::string& line,bool replay,bool both_axles=false) {
    using namespace stratadrive::central;
    LocalizationFrame frame;
    auto& stamp=frame.stamp;
    std::istringstream input(line);
    std::string op,extra;
    unsigned imu=0,gnss=0,wheel=0;
    double accel=0,gyro=0,x=0,y=0,speed=0,front=0;
    if(!(input>>op>>stamp.epoch>>stamp.clock>>stamp.frame>>stamp.source_ns>>imu>>accel>>gyro>>gnss>>x>>y) ||
        op!="LOC" || imu>1 || gnss>1 || (replay && (!(input>>wheel>>speed) || wheel>1)) ||
        (both_axles && (!replay || !(input>>front))) || (input>>extra))
        throw std::runtime_error("localization input layout");
    if(imu)frame.imu=LocalizationImu{stamp,accel,gyro};
    if(gnss)frame.gnss=LocalizationFix{stamp,x,y};
    if(wheel)frame.wheel=LocalizationWheel{stamp,speed};
    if(wheel && both_axles)frame.wheel->front_mps=front;
    return frame;
}


} // namespace stratadrive::m7_functional
