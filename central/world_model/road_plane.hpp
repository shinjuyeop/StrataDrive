#pragma once
#include "metric_world_model.hpp"
#include <algorithm>
#include <array>
#include <cmath>

namespace stratadrive::central {

// Dry flat straight fixture only. Measure the road relative to the moving
// camera from THIS depth exposure. Never modify the camera calibration or
// borrow slope from the previous frame.
struct RoadPlane {
    double offset_m=0, slope=0;
    double height(double distance_m) const noexcept {return offset_m+slope*distance_m;}
};

template<class Read>
std::optional<RoadPlane> flat_road_plane(const MetricCalibration& c,Read read) noexcept {
    // Pair nearby longitudinal samples 5 m apart. A broad patch, floor
    // discontinuity or foreground return at any anchor vetoes extrapolation.
    std::array<CameraPoint,56> hits{};
    std::array<double,28> slopes{};
    std::array<double,56> offsets{};
    constexpr std::array<double,7> lateral{-1.39,-1.15,-.575,0,.575,1.15,1.39};
    for(unsigned i=0;i<8;++i) {
        const double x=3.5+i+(i>=4?1.:0.);
        for(unsigned j=0;j<lateral.size();++j) {
            const auto pixel=project_to_image(c,{x+c.mount.x,lateral[j],c.ground_z_m});
            if(!pixel)return {};
            const auto k=i*lateral.size()+j;
            auto& point=hits[k];
            point=read(*pixel);
            point.x-=c.mount.x;
            point.z-=c.ground_z_m;
            if(!(std::abs(point.x-x)<.5 && std::abs(point.z)<.15))return {};
            if(i>=4) {
                const auto& prior=hits[k-slopes.size()];
                slopes[k-slopes.size()]=(point.z-prior.z)/(point.x-prior.x);
            }
        }
    }
    const auto median=[](auto& a) {
        std::sort(a.begin(),a.end());
        return (a[a.size()/2-1]+a[a.size()/2])*.5;
    };
    const double slope=median(slopes);
    for(unsigned i=0;i<hits.size();++i)offsets[i]=hits[i].z-slope*hits[i].x;
    const RoadPlane plane{median(offsets),slope};
    if(std::abs(plane.slope)>.01 || std::abs(plane.offset_m)>.02)return {};
    for(const auto& hit:hits)
        if(std::abs(hit.z-plane.height(hit.x))>.01)return {};
    return plane;
}
} // namespace stratadrive::central
