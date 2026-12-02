#include "m7_1f/classical_trace.hpp"

#include <fstream>
#include <iomanip>
#include <iostream>
#include <stdexcept>
#include <string>

using namespace stratadrive::central;
using namespace stratadrive::m7_functional;
namespace {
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
        if(argc!=3)throw std::runtime_error("classical replay ROUTE SPEED_CAP");
        std::ifstream file(argv[1]);
        std::string line;
        if(!std::getline(file,line) || line!="PROFILE M11-3")throw std::runtime_error("classical route");
        std::vector<RoutePoint> points;
        RoutePoint point;
        while(file>>point.x_m>>point.y_m)points.push_back(point);
        PlannerRouteConfig config;
        config.speed_cap_mps=std::stod(argv[2]);config.mass_kg=1696;config.closed_fixture_near_field=true;
        const PlanningRoute route(points,config);
        const ClassicalPlanner planner(route);
        const MetricWorldModel world;
        PlanGate gate(route);
        std::uint64_t seq=0;
        std::cout<<std::setprecision(17);
        while(std::getline(std::cin,line)) {
            std::istringstream in(line);
            ClassicalAudit audit;
            unsigned flags=0;
            in>>audit.release_ns>>flags;
            if(flags&1)in>>audit.pose.emplace();
            if(flags&2)in>>audit.capture_pose.emplace();
            if(flags&4)in>>audit.force.emplace();
            if(flags&8)in>>audit.scene.emplace();
            std::string extra;
            if(!in || in>>extra)throw std::runtime_error("classical replay input");
            if(flags==15) {
                const PlanningInput data{audit.release_ns,*audit.pose,*audit.scene,*audit.capture_pose,*audit.force};
                audit.candidate=planner.plan(data,world,++seq,audit.limits);
                audit.reason=audit.limits.reason;
                if(audit.candidate)gate.evaluate(*audit.candidate,data,world,audit.reason);
                for(std::size_t i=0;i<audit.scene->count;++i)
                    audit.relative[i]=world.relative(*audit.scene,audit.scene->tracks[i],*audit.pose,audit.release_ns,true);
            }
            classical_trace(std::cout,audit);std::cout<<'\n';
        }
        return 0;
    } catch(const std::exception& e) {
        std::cerr<<e.what()<<'\n';
        return 1;
    }
}
