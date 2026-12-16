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

inline constexpr double min_obstacle_height_m=.20,max_obstacle_height_m=2.75;

struct ScanRows {unsigned begin,end;};

// The far scan uses the registered 2K camera. At fixed pitch, projected
// row is a linear-fractional function of distance and height above this
// frame's plane. With positive axial depth its extrema lie at corners.
// Expand by a pixel on each side and preserve the original even-row phase.
inline ScanRows far_obstacle_rows(const MetricCalibration& c,const RoadPlane& plane,unsigned range) noexcept {
    constexpr ScanRows full{256,kNative2kHeight};
    double low=full.end,high=0.;
    for(double x:{25.,double(range)}) {
        for(double height:{min_obstacle_height_m,max_obstacle_height_m}) {
            const auto p=project_to_image(c,{c.mount.x+x,0.,c.ground_z_m+plane.height(x)+height});
            if(!p || !std::isfinite(p->v) || p->v<full.begin || p->v>=full.end)return full;
            low=std::min(low,p->v);
            high=std::max(high,p->v);
        }
    }
    return {std::max(full.begin,(unsigned(low)-1U)&~1U),std::min(full.end,unsigned(high)+2U)};
}

template<class Read>
std::optional<RoadPlane> flat_road_plane(const MetricCalibration& c,Read read) noexcept {
    // Pair nearby longitudinal samples 5 m apart. Reject broad changes
    // and independently verify any low transverse ridge in this exposure.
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
    // A narrow seam may raise one row of all seven rays. Never drop
    // isolated returns or accept a step, a hole or two disturbed rows.
    const auto residual=[&](const auto& p){return p.z-plane.height(p.x);};
    const auto bad=std::find_if(hits.begin(),hits.end(),[&](const auto& p){return std::abs(residual(p))>.01;});
    if(bad==hits.end())return plane;
    const auto row=static_cast<std::size_t>(bad-hits.begin())/lateral.size();
    const double station=3.5+row+(row>=4?1.:0.);
    for(std::size_t i=0;i<hits.size();++i) {
        const auto& hit=hits[i];
        const auto error=residual(hit);
        if(i/lateral.size()!=row) {
            if(std::abs(error)>.01)return {};
            continue;
        }
        if(!(error>.01 && error<=.03))return {};
        for(double delta:{-.30,.30}) {
            const auto x=station+delta;
            const auto pixel=project_to_image(c,{x+c.mount.x,lateral[i%lateral.size()],c.ground_z_m});
            if(!pixel)return {};
            auto p=read(*pixel);
            p.x-=c.mount.x;p.z-=c.ground_z_m;
            if(!(std::abs(p.x-x)<.5 && (p.x-hit.x)*delta>0 && std::abs(residual(p))<=.01))return {};
        }
    }
    return plane;
}
} // namespace stratadrive::central
