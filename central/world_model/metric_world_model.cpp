#include "metric_world_model.hpp"
#include "road_plane.hpp"

#include <algorithm>
#include <cmath>
#include <numeric>
#include <stdexcept>

namespace stratadrive::central {
namespace {
constexpr double minimum_range=2, maximum_range=25, corridor_half_width=1.25;
constexpr unsigned lateral_cells=5;
constexpr unsigned long_range=80, probe_range=120;
constexpr unsigned depth_range(MetricCorridorProfile profile) noexcept {
    return profile==MetricCorridorProfile::Flat120Probe?probe_range:
        profile==MetricCorridorProfile::LongStraightFixture?long_range:25U;
}
constexpr std::uint64_t maximum_observation_gap=150000000;

bool same_pair(const MetricPairIdentity& a,const MetricPairIdentity& b) noexcept {
    return a.episode==b.episode && a.ego==b.ego && a.rgb_sensor==b.rgb_sensor && a.depth_sensor==b.depth_sensor;
}
MetricPoint rotate(MetricPoint p,double yaw) noexcept {
    const auto c=std::cos(yaw),s=std::sin(yaw);
    return {c*p.x-s*p.y,s*p.x+c*p.y};
}
MetricPoint world_point(CameraPoint p,const LocalizationSnapshot& pose) noexcept {
    auto result=rotate({p.x,p.y},pose.state[2]);
    return {pose.state[0]+result.x,pose.state[1]+result.y};
}
MetricPoint relative_velocity(MetricPoint world,const LocalizationSnapshot& pose) noexcept {
    const auto velocity=rotate(world,-pose.state[2]);
    return {velocity.x-pose.state[3],velocity.y};
}
double pose_sigma(const LocalizationSnapshot& pose) noexcept {
    return std::sqrt(std::max(0.,pose.covariance[0][0]+pose.covariance[1][1]));
}
CameraPoint pixel_hit(const MetricCalibration& calibration,const DepthObservation& depth,CameraPixel pixel) noexcept {
    const auto u=static_cast<std::size_t>(pixel.u),v=static_cast<std::size_t>(pixel.v);
    const double axial=carla_axial_depth_m(depth.bgra+(v*depth.width+u)*4);
    return deproject_axial(calibration,{double(u)+.5,double(v)+.5},axial);
}
bool in_image(const DepthObservation& depth,CameraPixel pixel) noexcept {
    return pixel.u>=0 && pixel.v>=0 && pixel.u<depth.width && pixel.v<depth.height;
}
bool in_box(const ImageDetection& box,CameraPixel pixel) noexcept {
    return pixel.u>=box.x1 && pixel.u<box.x2 && pixel.v>=box.y1 && pixel.v<box.y2;
}

struct Surface {
    CameraPoint ego;
    double range=0,spread=0;
    bool dense=false;
};

std::optional<Surface> measure(const MetricCalibration& calibration,const DepthObservation& depth,
                               const ImageDetection& box,bool& outside,bool require_all_far=false,double limit=maximum_range) {
    struct Candidate { double axial; CameraPixel pixel; };
    std::array<Candidate,81> samples{};
    std::size_t count=0,far=0,total=0;
    double prior_row=-1;
    for(unsigned row=0;row<9;++row) {
        const auto v=std::floor(box.y1+(box.y2-box.y1)*(.40+((row+.5)/9)*.35));
        if(v==prior_row)continue;
        prior_row=v;
        double prior_column=-1;
        for(unsigned column=0;column<9;++column) {
            const auto u=std::floor(box.x1+(box.x2-box.x1)*(.35+((column+.5)/9)*.30));
            if(u==prior_column)continue;
            prior_column=u;
            ++total;
            const auto index=static_cast<std::size_t>(v)*depth.width+static_cast<std::size_t>(u);
            const auto axial=carla_axial_depth_m(depth.bgra+index*4);
            const CameraPixel pixel{u+.5,v+.5};
            const auto hit=deproject_axial(calibration,pixel,axial);
            const auto range=std::hypot(hit.x-calibration.mount.x,hit.y-calibration.mount.y);
            if(axial>0 && axial<999.9 && range>=minimum_range && range<=limit)
                samples[count++]={axial,pixel};
            else if(axial>0 && axial<999.9 && range>limit)++far;
        }
    }
    std::sort(samples.begin(),samples.begin()+static_cast<std::ptrdiff_t>(count),
        [](const auto& a,const auto& b){return a.axial<b.axial;});
    for(std::size_t begin=0;begin<count;) {
        auto end=begin+1;
        while(end<count && samples[end].axial-samples[end-1].axial<=.25+.01*samples[end-1].axial)++end;
        if(end-begin>=20) {
            std::array<double,81> u{},v{},deviation{};
            const auto middle=begin+(end-begin)/2;
            const auto axial=samples[middle].axial;
            for(auto i=begin;i<end;++i) {
                u[i]=samples[i].pixel.u;v[i]=samples[i].pixel.v;
                deviation[i]=std::abs(samples[i].axial-axial);
            }
            std::nth_element(u.begin()+begin,u.begin()+middle,u.begin()+end);
            std::nth_element(v.begin()+begin,v.begin()+middle,v.begin()+end);
            std::nth_element(deviation.begin()+begin,deviation.begin()+middle,deviation.begin()+end);
            const auto point=deproject_axial(calibration,{u[middle],v[middle]},axial);
            return Surface{point,std::hypot(point.x-calibration.mount.x,point.y-calibration.mount.y),1.4826*deviation[middle],
                           end-begin==samples.size() && samples[end-1].axial-samples[begin].axial<=.30};
        }
        begin=end;
    }
    outside=total>=20 && (require_all_far?far==total:4*far>=3*total);
    return std::nullopt;
}

// A distant label can drop below the RGB threshold before entering the
// metric horizon. In the straight fixture only, require the entire previous
// box to be beyond range in CURRENT depth. A measured lead may occupy
// part of the motion margin, but cannot explain a near hit in the old box.
// No track prediction, no obstacle removal from the depth corridor.
bool still_distant(const MetricCalibration& c,const DepthObservation& depth,const MetricTrack& track,
                   bool lone_vehicle,const MetricTrack* lead) {
    const auto age=depth.stamp.source_ns-track.source_ns;
    if(!age || age>maximum_observation_gap || track.observations || track.reason!=TrackReason::OutsideRange ||
       (track.class_id!=0 && track.class_id!=2 && track.class_id!=7))return false;
    const auto& b=track.image_box;
    const int pad=static_cast<int>(std::ceil(c.fx*track.unknown_speed_bound_mps*double(age)*1e-9/maximum_range));
    // The isolated flat straight has no vertical ingress. For a single
    // disappearing road vehicle allow 0.4 m of apparent vertical motion
    // per 100 ms (including suspension and perspective). Keep the full
    // lateral bound and inspect every pixel including the original box.
    const int vertical=lone_vehicle?int(std::ceil(c.fy*4.*double(age)*1e-9/maximum_range)):pad;
    const int left=int(b.x1)-pad,top=int(b.y1)-vertical;
    const int right=int(std::ceil(b.x2))+pad,bottom=int(std::ceil(b.y2))+vertical;
    // At most one such scan per S01 exposure. Cap work, never subsample
    // a large box or crop its motion margin to fit the budget.
    if(left<0 || top<0 || right>int(depth.width) || bottom>int(depth.height) ||
       (right-left)*(bottom-top)>32768)return false;
    for(int v=top;v<bottom;++v) {
        for(int u=left;u<right;++u) {
            const auto axial=carla_axial_depth_m(depth.bgra+(v*depth.width+u)*4);
            if(!(axial>0 && axial<999.9))return false;
            const auto p=deproject_axial(c,{u+.5,v+.5},axial);
            const double range=std::hypot(p.x-c.mount.x,p.y-c.mount.y);
            if(range>maximum_range)continue;
            // The expanded region can intersect a second, still tracked car.
            // Require both pixel ownership and the measured depth envelope.
            if(!lead || (u>=int(b.x1) && u<int(std::ceil(b.x2)) &&
                         v>=int(b.y1) && v<int(std::ceil(b.y2))) ||
               !in_box(lead->image_box,{u+.5,v+.5}) ||
               !(range>=lead->range_m-.30 && range<=lead->range_m+lead->half_length_m))return false;
        }
    }
    return true;
}

// In the isolated long straight there is no lateral ingress. Check the
// original vehicle box plus motion padding at full resolution in current
// depth. All returns must remain on the same side outside the measured
// corridor. This neither clears a cell nor extends the old observation.
bool vehicle_outside_straight(const MetricCalibration& c,const DepthObservation& depth,
                              const MetricTrack& lost,const MetricCorridor& corridor) {
    if((lost.class_id!=2 && lost.class_id!=7) || depth.stamp.source_ns<=lost.source_ns ||
       depth.stamp.source_ns>=lost.expires_ns || lost.unknown_speed_bound_mps!=8. ||
       (corridor.status!=CorridorStatus::ClearObserved && corridor.status!=CorridorStatus::DetectedObject) ||
       (lost.reason!=TrackReason::OutsideRange && lost.reason!=TrackReason::None &&
        lost.reason!=TrackReason::NeedObservations))return false;
    const auto age=depth.stamp.source_ns-lost.source_ns;
    if(age>maximum_observation_gap)return false;
    const auto& b=lost.image_box;
    const int side=b.x1>c.cx?1:b.x2<c.cx?-1:0;
    const double margin=corridor.half_width_m+8.*double(age)*1e-9;
    if(!side || (lost.observations && -side*lost.surface_ego_m.y<=
        margin+lost.half_width_m+2*lost.sigma_position_m.y))return false;
    // A measured vehicle can leave through a lateral image boundary.
    // Only the outward pad may be clipped. Keep every ray of the old
    // box, the inward pad and both vertical margins. Require the visible
    // edge itself to clear a full lifetime plus reaction at 8 m/s.
    constexpr double near_floor=6.25;
    const int inward=int(std::ceil(c.fx*8.*double(age)*1e-9/near_floor));
    const int vertical=int(std::ceil(c.fy*4.*double(age)*1e-9/near_floor));
    const int x0=int(b.x1),x1=int(std::ceil(b.x2)),y0=int(b.y1),y1=int(std::ceil(b.y2));
    if(lost.observations && (side>0?x1+inward>int(depth.width):x0-inward<0)) {
        const int left=side>0?x0-inward:0,right=side>0?int(depth.width):x1+inward;
        if(y0<vertical || y1+vertical>int(depth.height) ||
           (side>0?left<=c.cx:right>=c.cx) ||
           (right-left)*(y1-y0+2*vertical)>262144)return false;
        for(int row=y0-vertical;row<y1+vertical;++row) {
            for(int col=left;col<right;++col) {
                const auto axial=carla_axial_depth_m(depth.bgra+(row*depth.width+col)*4);
                if(!(axial>0 && axial<999.9))return false;
                const auto p=deproject_axial(c,{col+.5,row+.5},axial);
                if(-side*p.y<=margin)return false;
                if(col>=x0 && col<x1 && row>=y0 && row<y1 &&
                   (p.x-c.mount.x<near_floor || -side*p.y<=corridor.half_width_m+8.*(.20+.25)))
                    return false;
            }
        }
        return true;
    }
    // A smaller pixel pad is valid only when EVERY sampled ray
    // verifies its assumed range floor. Otherwise expand and recheck.
    int budget=32768;
    for(double floor_m:{50.,25.,12.5}) {
        bool nearer=false;
        const int h=int(std::ceil(c.fx*8.*double(age)*1e-9/floor_m));
        const int v=int(std::ceil(c.fy*4.*double(age)*1e-9/floor_m));
        const int left=int(b.x1)-h,right=int(std::ceil(b.x2))+h;
        const int top=int(b.y1)-v,bottom=int(std::ceil(b.y2))+v;
        budget-=(right-left)*(bottom-top);
        if(left<0 || top<0 || right>int(depth.width) || bottom>int(depth.height) ||
           budget<0)return false;
        for(int row=top;row<bottom;++row) {
            for(int col=left;col<right;++col) {
                const auto axial=carla_axial_depth_m(depth.bgra+(row*depth.width+col)*4);
                if(!(axial>0 && axial<999.9))return false;
                const auto p=deproject_axial(c,{col+.5,row+.5},axial);
                const bool original=col>=int(b.x1) && col<int(std::ceil(b.x2)) &&
                    row>=int(b.y1) && row<int(std::ceil(b.y2));
                if(-side*p.y<=margin+(original?lost.half_width_m:0.))return false;
                if(p.x-c.mount.x<floor_m)nearer=true;
            }
        }
        if(!nearer)return true;
    }
    return false;
}

const MetricTrack* measured_lead(const MetricScene& scene,bool long_straight=false) noexcept {
    const MetricTrack* lead=nullptr;
    for(std::size_t i=0;i<scene.count;++i) {
        const auto& t=scene.tracks[i];
        if(t.class_id!=2 || !t.observations)continue;
        if(lead || t.status!=TrackStatus::PositionVelocity || t.observations<4 ||
           t.frame!=scene.capture.frame || t.source_ns!=scene.capture.source_ns ||
           !(long_straight ? t.velocity_world_mps.x>=-.40 && t.velocity_world_mps.x<=8. &&
             std::abs(t.velocity_world_mps.y)*(maximum_observation_gap*1e-9)<=.15 :
             t.velocity_world_mps.x>=.40))return nullptr;
        lead=&t;
    }
    return lead;
}

bool same_vehicle_surface(const MetricTrack& reference,const MetricTrack& other,double dt) noexcept {
    const auto& a=reference.image_box;
    const auto& b=other.image_box;
    const auto overlap=std::max(0.,std::min(a.x2,b.x2)-std::max(a.x1,b.x1))*
                       std::max(0.,std::min(a.y2,b.y2)-std::max(a.y1,b.y1));
    const auto area=(a.x2-a.x1)*(a.y2-a.y1)+(b.x2-b.x1)*(b.y2-b.y1)-overlap;
    const auto dx=reference.surface_world_m.x+reference.velocity_world_mps.x*dt-other.surface_world_m.x;
    const auto dy=reference.surface_world_m.y+reference.velocity_world_mps.y*dt-other.surface_world_m.y;
    return area>0 && overlap>=.90*area && std::hypot(dx,dy)<=.15;
}

const MetricTrack* single_ranged_vehicle(const MetricScene& scene) noexcept {
    if(scene.status!=MetricStatus::Observed || scene.corridor.status!=CorridorStatus::DetectedObject)
        return nullptr;
    const MetricTrack* vehicle=nullptr;
    for(std::size_t i=0;i<scene.count;++i) {
        const auto& t=scene.tracks[i];
        if(!t.observations)continue;
        if(vehicle || (t.class_id!=2 && t.class_id!=7) || t.status==TrackStatus::Unavailable ||
           t.frame!=scene.capture.frame || t.source_ns!=scene.capture.source_ns)return nullptr;
        vehicle=&t;
    }
    return vehicle;
}

// D-FINE can place both a car and a truck label on one visible surface.
// Keep both observations. A disappeared truck label is redundant only if
// the same measured car also explained it at the preceding exposure.
void mark_coincident_vehicle(MetricScene& scene,const MetricScene& previous,bool long_straight) noexcept {
    if(scene.status!=MetricStatus::Observed || scene.corridor.status!=CorridorStatus::DetectedObject)return;
    // Association uses lateral travel over the full admissible exposure
    // gap, not the longitudinal threshold that controls following. The two
    // car/truck surface errors are still checked independently below.
    const auto* lead=measured_lead(scene,long_straight);
    if(!lead)return;
    // Count ranged surfaces here. An unrelated distant label is still
    // handled separately by the loss check and the planner.
    MetricTrack* other=nullptr;
    for(std::size_t i=0;i<scene.count;++i) {
        auto& t=scene.tracks[i];
        if(!t.observations || &t==lead)continue;
        if(other || t.class_id!=7)return;
        other=&t;
    }
    if(!other || other->source_ns>lead->source_ns)return;
    const auto& car=*lead;
    auto& truck=*other;
    const auto age=car.source_ns-truck.source_ns;
    if(age>maximum_observation_gap)return;
    if(long_straight && truck.observations>=3) {
        // A persistent second label carries its own velocity. Require
        // agreement of both motion fits and of the preceding pairing.
        const auto end=previous.tracks.begin()+static_cast<std::ptrdiff_t>(previous.count);
        const auto prior=std::find_if(previous.tracks.begin(),end,[&](const auto& t){
            return t.track_id==truck.track_id && t.frame==previous.capture.frame &&
                   t.reason==TrackReason::CoincidentVehicleLabel;
        });
        // Compare the surfaces at the midpoint of the exposure gap.
        // A constant acceleration changes both endpoint velocities. Using
        // the lost fit alone for the entire gap biases the predicted range.
        // Never modify either measured track or its stopping bound.
        auto midpoint=truck;
        midpoint.velocity_world_mps={(truck.velocity_world_mps.x+car.velocity_world_mps.x)*.5,
                                     (truck.velocity_world_mps.y+car.velocity_world_mps.y)*.5};
        if(prior==end || !std::any_of(previous.tracks.begin(),end,[&](const auto& t){
               return t.track_id==car.track_id && t.frame==previous.capture.frame;
           }) || (age?prior->status:truck.status)!=TrackStatus::PositionVelocity ||
           !(std::hypot(truck.velocity_world_mps.x-car.velocity_world_mps.x,
                        truck.velocity_world_mps.y-car.velocity_world_mps.y)*.15<=.15) ||
           !same_vehicle_surface(midpoint,car,double(age)*1e-9))return;
    }
    if(age) {
        const auto end=previous.tracks.begin()+static_cast<std::ptrdiff_t>(previous.count);
        if(truck.reason!=TrackReason::Lost || truck.frame!=previous.capture.frame ||
           !std::any_of(previous.tracks.begin(),end,[&](const MetricTrack& t){
               return t.track_id==car.track_id && t.frame==truck.frame;
           }) || !std::any_of(previous.tracks.begin(),end,[&](const MetricTrack& t){
               return t.track_id==truck.track_id && t.reason==TrackReason::CoincidentVehicleLabel;
           }))return;
    } else if(truck.status==TrackStatus::Unavailable)return;
    if(same_vehicle_surface(car,truck,-double(age)*1e-9))
        truck.reason=TrackReason::CoincidentVehicleLabel;
}

// Two almost identical car detections may swap association order on
// the next exposure. Keep the vanished identity and its original expiry.
// A position-only return cannot inherit the earlier velocity estimate.
void mark_duplicate_car_loss(MetricScene& scene,const MetricScene& prior) noexcept {
    if(scene.count!=2 || prior.count!=2 || scene.status!=MetricStatus::Observed ||
       prior.status!=MetricStatus::Observed || prior.corridor.status!=CorridorStatus::DetectedObject ||
       scene.corridor.status!=CorridorStatus::DetectedObject ||
       !scene.corridor.first_obstacle_m || *scene.corridor.first_obstacle_m!=scene.corridor.clear_to_m)return;
    const auto& current=scene.tracks[0];
    auto& lost=scene.tracks[1];
    if(current.class_id!=2 || current.status!=TrackStatus::PositionOnly || current.observations!=2 ||
       current.frame!=scene.capture.frame || current.source_ns!=scene.capture.source_ns ||
       lost.class_id!=2 || lost.status!=TrackStatus::Unavailable || lost.reason!=TrackReason::Lost ||
       lost.observations<4 || lost.frame!=prior.capture.frame || lost.source_ns!=prior.capture.source_ns ||
       lost.source_ns>=current.source_ns || current.source_ns-lost.source_ns>maximum_observation_gap ||
       !(std::hypot(lost.velocity_world_mps.x,lost.velocity_world_mps.y)<.40))return;
    const auto i=prior.tracks[0].track_id==lost.track_id?0U:1U;
    const auto& original=prior.tracks[i];
    const auto& twin=prior.tracks[1-i];
    if(original.track_id!=lost.track_id || original.status!=TrackStatus::PositionVelocity ||
       twin.track_id!=current.track_id || twin.class_id!=2 ||
       twin.frame!=lost.frame || twin.source_ns!=lost.source_ns ||
       twin.status!=TrackStatus::PositionOnly || twin.observations!=1 ||
       !same_vehicle_surface(original,twin,0.) ||
       !same_vehicle_surface(original,current,double(current.source_ns-lost.source_ns)*1e-9))return;
    lost.reason=TrackReason::DuplicateCarLoss;
}

void extents(MetricTrack& track) noexcept {
    switch(track.class_id) {
    case 0:track.half_length_m=.45;track.half_width_m=.45;track.unknown_speed_bound_mps=3;break;
    case 1:case 3:track.half_length_m=1.2;track.half_width_m=.55;track.unknown_speed_bound_mps=6;break;
    case 5:case 7:track.half_length_m=6.5;track.half_width_m=1.4;track.unknown_speed_bound_mps=8;break;
    default:track.half_length_m=2.7;track.half_width_m=1.2;track.unknown_speed_bound_mps=8;
    }
}

// A small elevated car box can be a patch of a roadside barrier. Require
// contiguous depth well beyond BOTH edges, not just a flat box interior.
// This test is restricted to the registered 960 camera on the flat fixture.
// Keep the solid panel and stepped divider proofs independent. The latter
// requires a dense, nearer base below every column of the elevated panel.
enum class SideProfile { Solid, Stepped };
using SideStrip=std::array<MetricPoint,4>;
std::optional<SideStrip> side_strip(const MetricCalibration& c,const DepthObservation& depth,
                                   const LocalizationSnapshot& pose,const MetricTrack& track,
                                   SideProfile profile) {
    const auto& box=track.image_box;
    if(track.class_id!=2 || (track.observations!=1 && track.observations!=2) || std::abs(pose.state[3])>.6 ||
       box.x2-box.x1<8 || box.x2-box.x1>96 || box.y2-box.y1<4 || box.y2-box.y1>32 ||
       box.x1<1 || box.y1<1 || box.x2>=depth.width-1 || box.y2>=depth.height-1)return {};
    const int mid=static_cast<int>((box.x1+box.x2)/2);
    const double row=std::floor((box.y1+box.y2)/2);
    const int top=static_cast<int>(box.y1),bottom=static_cast<int>(box.y2);
    const bool stepped=profile==SideProfile::Stepped;
    // A median only proposes the reference line. Every pixel, including
    // pixels outside the detector box, must pass the checks below.
    std::array<CameraPoint,257> columns{};
    const auto column=[&](int u) {
        if(!stepped)return pixel_hit(c,depth,{double(u),row});
        std::array<double,33> samples{};
        const auto end=samples.begin()+(bottom-top+1);
        for(int v=top;v<=bottom;++v)
            samples[v-top]=carla_axial_depth_m(depth.bgra+(v*depth.width+u)*4);
        const auto median=samples.begin()+(end-samples.begin())/2;
        std::nth_element(samples.begin(),median,end);
        return deproject_axial(c,{u+.5,row+.5},*median);
    };
    const auto center=columns[128]=column(mid);
    const auto sign=center.y>0?1:-1;
    const double clearance=corridor_half_width+track.half_width_m+2*track.sigma_position_m.y;
    if(!(std::abs(center.y)>clearance && center.x>c.mount.x+5 && center.x<c.mount.x+19))return {};
    int near=mid,far=mid;
    // Follow the projected wall from the middle of the box towards the
    // camera and the vanishing point. Bound both scans and the pixel work.
    const auto extend=[&](int& u,int step,double length) {
        auto last=center;
        for(unsigned i=0;i<128;++i) {
            u+=step;
            if(u<0 || u>=int(depth.width))return false;
            const auto hit=columns[128+u-mid]=column(u);
            const double dx=(hit.x-last.x)*step*sign;
            if(dx<0 || dx>.30 || sign*hit.y<=clearance || hit.x>c.mount.x+maximum_range)return false;
            if(std::abs(hit.x-center.x)>=length)return true;
            last=hit;
        }
        return false;
    };
    if(!extend(near,-sign,2.5) || !extend(far,sign,5.5))return {};
    const auto a=columns[128+near-mid],b=columns[128+far-mid];
    const double slope=(b.y-a.y)/(b.x-a.x);
    const int lo=std::min(near,far),hi=std::max(near,far);
    if(std::abs(slope)>.30 || lo>=box.x1 || hi<=box.x2 ||
       b.x-a.x<=2*track.half_length_m)return {};
    const auto error=[&](CameraPoint p){return std::abs(p.y-a.y-slope*(p.x-a.x));};
    SideStrip endpoints{world_point(a,pose),world_point(b,pose)};
    unsigned background=0;
    double previous_inset=0;
    for(int u=lo;u<=hi;++u) {
        const auto hit=columns[128+u-mid];
        unsigned behind=0;
        for(int v=top;v<=bottom;++v) {
            const auto p=pixel_hit(c,depth,{double(u),double(v)});
            // Only a measured return beyond the entire working range can
            // pass through a mesh. Zero, saturation and foreground fail.
            if(stepped && p.x>c.mount.x+maximum_range) {
                if(carla_axial_depth_m(depth.bgra+(v*depth.width+u)*4)>=1000.)return {};
                ++behind;
                continue;
            }
            if(error(p)>.08 || std::abs(p.x-hit.x)>.30 || p.z-c.ground_z_m<1.5 ||
               sign*p.y<=clearance)return {};
        }
        if(stepped) {
            if(2*behind>=unsigned(bottom-top+1))return {};
            background+=behind;
            const auto upper=project_to_image(c,{hit.x,hit.y,c.ground_z_m+.9});
            const auto lower=project_to_image(c,{hit.x,hit.y,c.ground_z_m+.5});
            if(!upper || !lower || !in_image(depth,*upper) || !in_image(depth,*lower) ||
               int(upper->v)<=bottom || int(lower->v)<=int(upper->v))return {};
            // A continuous raised footing must stand proud of the panel,
            // remain outside the corridor and have no foreground or gaps.
            double first_inset=0;
            for(int v=int(upper->v);v<=int(lower->v);++v) {
                const auto base=pixel_hit(c,depth,{double(u),double(v)});
                const double inset=sign*(a.y+slope*(base.x-a.x)-base.y);
                if(inset<.05 || inset>.25 || sign*base.y<=clearance ||
                   base.z-c.ground_z_m<.3 || base.z-c.ground_z_m>1.1)return {};
                if(v==int(upper->v)) {
                    if(std::abs(base.z-c.ground_z_m-.9)>.2 ||
                       (u>lo && std::abs(inset-previous_inset)>.08))return {};
                    first_inset=previous_inset=inset;
                    if(u==near)endpoints[2]=world_point(base,pose);
                    if(u==far)endpoints[3]=world_point(base,pose);
                }
                if(std::abs(inset-first_inset)>.08 ||
                   (v==int(lower->v) && std::abs(base.z-c.ground_z_m-.5)>.2))return {};
            }
            continue;
        }
        // Require a base at the same surface. A panel suspended over the
        // roadway or a closer foreground return cannot support the strip.
        for(double height:{.5,.9}) {
            const auto pixel=project_to_image(c,{hit.x,hit.y,c.ground_z_m+height});
            if(!pixel || !in_image(depth,*pixel))return {};
            const auto base=pixel_hit(c,depth,*pixel);
            if(error(base)>.25 || sign*base.y<=clearance || std::abs(base.z-c.ground_z_m-height)>.2)return {};
        }
    }
    if(100*background>unsigned((hi-lo+1)*(bottom-top+1)))return {};
    return endpoints;
}

bool same_strip(const SideStrip& original,const SideStrip& current) {
    const double dx=original[1].x-original[0].x,dy=original[1].y-original[0].y;
    for(unsigned i=0;i<original.size();++i) {
        const double x=current[i].x-original[i].x,y=current[i].y-original[i].y;
        // Endpoints can slide along the wall as the camera moves. Do not
        // accept the same amount of motion towards the driving corridor.
        if(!(std::hypot(x,y)<=.25 && std::abs(dx*y-dy*x)<=.08*std::hypot(dx,dy)))return false;
    }
    return true;
}

// Two detections on one track require a solid panel AND a continuous
// projecting base. Neither an ordinary flat wall nor a mesh suffices.
// Check both boxes on the second exposure before freezing its endpoints.
bool confirm_divider(const MetricCalibration& calibration,const DepthObservation& depth,
                     const LocalizationSnapshot& pose,const MetricTrack& track,
                     const MetricTrack* first,std::array<std::optional<SideStrip>,2>& strips) {
    for(const auto profile:{SideProfile::Solid,SideProfile::Stepped}) {
        auto& anchor=strips[static_cast<unsigned>(profile)];
        if(!anchor)return false;
        const auto current=side_strip(calibration,depth,pose,track,profile);
        if(!current || !same_strip(*anchor,*current))return false;
        if(first) {
            const auto retained=side_strip(calibration,depth,pose,*first,profile);
            if(!retained || !same_strip(*anchor,*retained) || !same_strip(*retained,*current))return false;
            anchor=current;
        }
    }
    return true;
}

MetricCorridor observe_corridor(const MetricCalibration& calibration,const DepthObservation& depth,
                               const MetricScene& scene,MetricCorridorProfile profile) {
    MetricCorridor result;
    const auto range=depth_range(profile);
    const bool distant=range>25;
    const unsigned longitudinal_cells=range-2;
    const bool wider=distant || profile==MetricCorridorProfile::WideFlatFixture || profile==MetricCorridorProfile::WideStraightFixture;
    result.near_blind_m=calibration.mount.x+minimum_range;
    result.clear_to_m=result.near_blind_m;
    result.far_limit_m=result.near_blind_m+longitudinal_cells;
    result.half_width_m=distant?1.65:wider?1.45:corridor_half_width;
    const unsigned columns=lateral_cells+(distant?4:wider?2:0);
    result.total_ground_cells=longitudinal_cells*columns;
    // Pre-declared road samples support only the flat, ego-aligned corridor.
    std::array<unsigned,probe_range-2> supported{},edge_support{},obstacle{},linked{};
    RoadPlane plane;
    if(distant) {
        const auto fitted=flat_road_plane(calibration,[&](CameraPixel pixel) {
            return in_image(depth,pixel)?pixel_hit(calibration,depth,pixel):CameraPoint{};
        });
        if(!fitted)return result;
        plane=*fitted;
    }
    for(unsigned i=0;i<longitudinal_cells;++i) {
        const double x=result.near_blind_m+i+.5;
        for(unsigned j=0;j<columns;++j) {
            const bool edge=j>=lateral_cells;
            const double edge_y=j>=lateral_cells+2?1.60:1.39;
            const double y=edge?((j-lateral_cells)%2==0?-edge_y:edge_y):.575*(double(j)-2);
            const auto pixel=project_to_image(calibration,{x,y,calibration.ground_z_m+plane.height(x-calibration.mount.x)});
            if(!pixel || !in_image(depth,*pixel))continue;
            const auto hit=pixel_hit(calibration,depth,*pixel);
            if(std::abs(hit.z-calibration.ground_z_m-plane.height(hit.x-calibration.mount.x))<=.15 && std::abs(hit.x-x)<=.35+.025*x) {
                if(edge)++edge_support[i];else ++supported[i];
            }
        }
    }
    // Observed raised surfaces use depth alone. The detector can associate
    // support but cannot create a clear cell or suppress a nearer return.
    // Preserve the angular sampling lattice at both registered resolutions.
    const auto sample=[&](unsigned u,unsigned v,bool far) {
        const CameraPixel pixel{double(u),double(v)};
        const auto hit=pixel_hit(calibration,depth,pixel);
        const double forward=hit.x-result.near_blind_m;
        const double height=hit.z-calibration.ground_z_m-plane.height(hit.x-calibration.mount.x);
        if(forward<0 || forward>=longitudinal_cells || std::abs(hit.y)>result.half_width_m ||
           height<min_obstacle_height_m || height>max_obstacle_height_m || (forward>=23)!=far)return;
        const auto cell=static_cast<std::size_t>(forward);
        ++obstacle[cell];
        for(std::size_t i=0;i<scene.count;++i) {
            const auto& track=scene.tracks[i];
            if(track.status!=TrackStatus::Unavailable && in_box(track.image_box,pixel) &&
               std::abs(hit.x-track.surface_ego_m.x)<=track.half_length_m+2*track.sigma_position_m.x) {
                ++linked[cell];
                break;
            }
        }
    };
    const unsigned stride=16*depth.width/kNative2kWidth;
    for(unsigned v=256*depth.height/kNative2kHeight;v+stride/2<depth.height;v+=stride)
        for(unsigned u=stride/2;u+stride/2<depth.width;u+=stride)sample(u,v,false);
    if(distant) {
        // From 25 to 80 m, 2 pixels span at most 0.125 m. The full
        // 1.65 m half-width fits within 96 pixels at 25 m. Include all
        // heights in the near scan. Bound the far rows using the fitted plane.
        // For the 120 m probe cover every column and row. A single
        // pixel spans up to 9.4 cm at 120 m. Keep the 80 m grid unchanged.
        const unsigned step=range==probe_range?1:2;
        const auto rows=far_obstacle_rows(calibration,plane,range);
        for(unsigned v=rows.begin;v<rows.end;v+=step)
            for(unsigned u=depth.width/2-96;u<=depth.width/2+96;u+=step)sample(u,v,true);
    }
    result.supported_ground_cells=std::accumulate(supported.begin(),supported.end(),0U)+
        std::accumulate(edge_support.begin(),edge_support.end(),0U);
    bool gap=false;
    for(unsigned i=0;i<longitudinal_cells;++i) {
        if(obstacle[i]>=3) {
            result.first_obstacle_m=result.near_blind_m+i;
            result.status=obstacle[i]-linked[i]>=3?CorridorStatus::UnassociatedObject:
                gap?CorridorStatus::InsufficientSupport:CorridorStatus::DetectedObject;
            return result;
        }
        if(supported[i]>=4 && edge_support[i]==columns-lateral_cells && !gap)result.clear_to_m=result.near_blind_m+i+1;
        else gap=true;
    }
    result.status=gap?CorridorStatus::InsufficientSupport:CorridorStatus::ClearObserved;
    return result;
}
} // namespace

double carla_axial_depth_m(const std::uint8_t* bgra) noexcept {
    const unsigned code=unsigned(bgra[2])+256U*bgra[1]+65536U*bgra[0];
    return 1000.*code/16777215.;
}

CameraPoint deproject_axial(const MetricCalibration& c,CameraPixel p,double depth) noexcept {
    const auto up=depth*(c.cy-p.v)/c.fy;
    const auto cosine=std::cos(c.pitch_rad),sine=std::sin(c.pitch_rad);
    return {c.mount.x+cosine*depth-sine*up,c.mount.y+depth*(c.cx-p.u)/c.fx,
            c.mount.z+sine*depth+cosine*up};
}

std::optional<CameraPixel> project_to_image(const MetricCalibration& c,CameraPoint p) noexcept {
    const double x=p.x-c.mount.x,y=p.y-c.mount.y,z=p.z-c.mount.z;
    const double cosine=std::cos(c.pitch_rad),sine=std::sin(c.pitch_rad);
    const double forward=cosine*x+sine*z;
    if(!std::isfinite(forward) || forward<=0)return std::nullopt;
    return CameraPixel{c.cx-c.fx*y/forward,c.cy-c.fy*(-sine*x+cosine*z)/forward};
}

MetricCalibration metric_calibration(MetricCameraProfile profile) noexcept {
    const auto camera=camera_contract(profile);
    MetricCalibration calibration;
    calibration.revision=camera.revision;
    calibration.fx=calibration.fy=calibration.cx=camera.width/2.;
    calibration.cy=camera.height/2.;
    return calibration;
}

MetricWorldModel::MetricWorldModel(MetricCalibration calibration,MetricCorridorProfile corridor,MetricCameraProfile profile):
    calibration_(calibration),corridor_profile_(corridor),camera_(camera_contract(profile)),
    perception_(Native2kTiming::FunctionalSimulation,profile) {
    const auto registered=metric_calibration(profile);
    const auto values=[](const MetricCalibration& c) {
        return std::array<double,9>{c.fx,c.fy,c.cx,c.cy,c.mount.x,c.mount.y,c.mount.z,c.pitch_rad,c.ground_z_m};
    };
    if(depth_range(corridor)>25 && calibration.revision!=1)
        throw std::invalid_argument("long-range fixture requires full-resolution depth");
    if(calibration_.revision!=registered.revision || values(calibration_)!=values(registered))
        throw std::invalid_argument("unregistered metric calibration");
}

bool MetricWorldModel::start_session(Native2kSession session,MetricPairIdentity pair) noexcept {
    if(!pair.episode || !pair.ego || !pair.rgb_sensor || !pair.depth_sensor ||
       pair.rgb_sensor==pair.depth_sensor || !perception_.start_session(session))return false;
    pair_=pair;
    scene_={};
    side_={};
    histories_={};
    return true;
}

void MetricWorldModel::reject(Native2kNow now,MetricReason reason) {
    perception_.unavailable(now);
    histories_={};
    scene_={};
    side_={};
    scene_.reason=reason;
}

void MetricWorldModel::missing(Native2kNow now) { reject(now,MetricReason::MissingDepth); }

bool MetricWorldModel::ingest(const Native2kFrame& rgb,MetricPairIdentity rgb_pair,
                               const DepthObservation& depth,Native2kNow now,const Localization& loc) {
    if(!same_pair(pair_,rgb_pair) || !same_pair(pair_,depth.pair) ||
       depth.stamp.epoch!=rgb.epoch || depth.stamp.clock!=rgb.source_clock ||
       depth.revision!=calibration_.revision || rgb.calibration_revision!=calibration_.revision) {
        reject(now,MetricReason::PairIdentity);return false;
    }
    if(depth.stamp.frame!=rgb.frame || depth.stamp.source_ns!=rgb.source_ns ||
       depth.received_wall_ns<perception_.session().wall_enable_ns || depth.received_wall_ns>now.wall_ns) {
        reject(now,MetricReason::BadTime);return false;
    }
    if(!depth.bgra || depth.width!=camera_.width || depth.height!=camera_.height ||
       depth.bytes!=std::size_t(camera_.width)*camera_.height*4) {
        reject(now,MetricReason::DepthLayout);return false;
    }
    if(!perception_.receive(rgb,now)) {reject(now,MetricReason::Perception);return false;}
    const auto* capture=loc.at_frame(rgb.frame,rgb.source_ns);
    if(!capture || capture->stamp.epoch!=rgb.epoch || capture->stamp.clock!=rgb.source_clock) {
        reject(now,MetricReason::CapturePose);return false;
    }
    fuse(depth,*capture,now.source_ns);
    scene_.rgb_received_wall_ns=rgb.received_wall_ns;
    scene_.admitted_ns=now.source_ns;
    return true;
}

void MetricWorldModel::fuse(const DepthObservation& depth,const LocalizationSnapshot& pose,
                            std::uint64_t admission_ns) {
    // Count only tracks still alive at this exposure. At 10 Hz the
    // second interval can be a few ns short of the 200 ms lifetime.
    // A retained label can thus expire between exposures even when it
    // was already absent from the published planner view.
    const auto previous=corridor_profile_==MetricCorridorProfile::WideStraightFixture?
        snapshot(pose.stamp.source_ns):
        // On the long route, a lost label can expire between the new
        // exposure and admission. It cannot constrain any new published
        // snapshot or establish a second surface at admission.
        depth_range(corridor_profile_)>25?snapshot(admission_ns):scene_;
    const auto old_histories=histories_;
    histories_={};
    scene_={};
    scene_.pair=pair_;
    scene_.capture=pose.stamp;
    scene_.revision=calibration_.revision;
    scene_.depth_received_wall_ns=depth.received_wall_ns;
    scene_.expires_ns=pose.stamp.source_ns+kFunctionalSceneLifetimeNs;
    scene_.status=MetricStatus::Observed;
    scene_.reason=MetricReason::None;
    const auto& tracks=perception_.tracks();
    scene_.detector_empty=tracks.count==0;
    for(std::size_t i=0;i<tracks.count;++i) {
        const auto& image_track=tracks.tracks[i];
        const auto& observation=image_track.history[image_track.count-1];
        auto& track=scene_.tracks[scene_.count++];
        track.track_id=image_track.id;
        track.frame=observation.frame;
        track.source_ns=observation.source_ns;
        track.expires_ns=scene_.expires_ns;
        track.class_id=observation.detection.class_id;
        track.confidence=observation.detection.score;
        track.image_box=observation.detection;
        extents(track);
        bool outside=false;
        const auto surface=measure(calibration_,depth,track.image_box,outside,false,
            depth_range(corridor_profile_));
        if(!surface) {
            track.reason=outside?TrackReason::OutsideRange:TrackReason::DepthUnsupported;
            if(!outside) {
                scene_.status=MetricStatus::Incomplete;
                scene_.reason=MetricReason::MissingDepth;
            }
            continue;
        }
        track.range_m=surface->range;
        track.surface_ego_m={surface->ego.x,surface->ego.y};
        track.surface_world_m=world_point(surface->ego,pose);
        const auto sigma=.06+.005*surface->range+surface->spread+pose_sigma(pose);
        const auto yaw_offset=std::hypot(surface->ego.x,surface->ego.y);
        track.sigma_position_m={sigma,sigma+yaw_offset*std::sqrt(std::max(0.,pose.covariance[2][2]))};
        auto& history=histories_[i];
        const auto old=std::find_if(old_histories.begin(),old_histories.end(),
            [&](const auto& h){return h.id==track.track_id && h.size>0;});
        if(old!=old_histories.end()) {
            const auto& recent=old->samples[old->size-1];
            const auto gap=track.source_ns-recent.ns;
            if(gap<=maximum_observation_gap) {
                const auto distance=std::hypot(recent.point.x-track.surface_world_m.x,
                                               recent.point.y-track.surface_world_m.y);
                if(distance>.50+track.unknown_speed_bound_mps*double(gap)*1e-9) {
                    track.reason=TrackReason::GeometryDiscontinuity;
                    scene_.status=MetricStatus::Incomplete;
                    scene_.reason=MetricReason::MissingDepth;
                    continue;
                }
                history=*old;
            }
        }
        update_motion(track,pose,history);
    }
    // Lost records are never depth support. Establish the actual visible
    // surface before reconciling identities.
    scene_.corridor=observe_corridor(calibration_,depth,scene_,corridor_profile_);
    const MetricTrack* reclassified=nullptr;
    if(corridor_profile_==MetricCorridorProfile::WideStraightFixture) {
        const auto* prior=single_ranged_vehicle(previous);
        const auto* next=single_ranged_vehicle(scene_);
        if(prior && next && prior->class_id!=next->class_id && prior->track_id!=next->track_id &&
           prior->status==TrackStatus::PositionVelocity && prior->observations>=3 &&
           prior->velocity_world_mps.x>=.40 && next->observations==1 &&
           next->source_ns>prior->source_ns && next->source_ns<prior->expires_ns &&
           next->source_ns-prior->source_ns<=maximum_observation_gap &&
           same_vehicle_surface(*prior,*next,double(next->source_ns-prior->source_ns)*1e-9)) {
            // Keep the new detection, class, ID and clock. Only measured
            // positions from the same moving surface enter the motion fit.
            const auto old=std::find_if(old_histories.begin(),old_histories.end(),
                [&](const History& h){return h.id==prior->track_id && h.size==prior->observations;});
            if(old!=old_histories.end()) {
                const auto i=static_cast<std::size_t>(next-scene_.tracks.data());
                auto merged=*old;
                auto vehicle=*next;
                update_motion(vehicle,pose,merged);
                if(vehicle.status==TrackStatus::PositionVelocity) {
                    histories_[i]=merged;
                    scene_.tracks[i]=vehicle;
                    reclassified=prior;
                }
            }
        }
    }
    // Compare actual detections. A Lost record carried from an older frame
    // is not a second new disappearance. It keeps its own expiry below.
    const auto current_end=scene_.tracks.begin()+static_cast<std::ptrdiff_t>(tracks.count);
    // During following a detector may assign a fresh ID to a smaller far
    // label. New detections are evaluated independently. Only disappeared
    // tracks compete for the one expanded depth check. Peripheral far
    // losses keep their original expiry and cannot consume this check.
    const MetricTrack* recheck=nullptr;
    if(corridor_profile_==MetricCorridorProfile::WideStraightFixture) {
        const auto* lead=measured_lead(scene_);
        const auto* prior=lead?measured_lead(previous):nullptr;
        const bool following=lead!=nullptr;
        std::size_t retained=0;
        for(std::size_t i=0;i<previous.count;++i) {
            const auto& old=previous.tracks[i];
            if(old.frame!=previous.capture.frame)continue;
            if(&old==reclassified) {++retained;continue;}
            if(std::any_of(scene_.tracks.begin(),current_end,
                    [&](const auto& current){return current.track_id==old.track_id;})) {
                ++retained;
                continue;
            }
            if(following && old.reason==TrackReason::OutsideRange &&
               !overlaps_corridor_bearing(old.image_box,previous.revision))continue;
            // A second label on the same tracked lead is retained as Lost
            // and checked again by mark_coincident_vehicle. It cannot use
            // the far-depth scan or veto a check on an unrelated far box.
            if(prior && prior->track_id==lead->track_id &&
               old.reason==TrackReason::CoincidentVehicleLabel)continue;
            if(recheck) {recheck=nullptr;break;}
            recheck=&old;
        }
        if(!following && retained!=tracks.count)recheck=nullptr;
    }
    unsigned side_checks=0;
    for(std::size_t i=0;i<previous.count && scene_.count<scene_.tracks.size();++i) {
        if(&previous.tracks[i]==reclassified)continue;
        auto lost=previous.tracks[i];
        if(lost.expires_ns<=pose.stamp.source_ns)continue;
        if(std::any_of(scene_.tracks.begin(),current_end,[&](const auto& t){return t.track_id==lost.track_id;}))continue;
        // A far vehicle label can disappear while another vehicle box
        // still covers the same bearing (duplicate labels or background
        // just above a roof). Check the old rays in CURRENT depth. Every
        // sampled pixel must be valid and beyond the measurement horizon.
        // A measured surface or a depth hole stays lost.
        const auto vehicle=[](const MetricTrack& t){return t.class_id==2 || t.class_id==7;};
        const auto& box=lost.image_box;
        const double bearing=(box.x1+box.x2)*.5;
        if((corridor_profile_==MetricCorridorProfile::WideFlatFixture ||
            corridor_profile_==MetricCorridorProfile::WideStraightFixture) &&
           lost.reason==TrackReason::OutsideRange && vehicle(lost) &&
           pose.stamp.source_ns-lost.source_ns<=maximum_observation_gap &&
           std::any_of(scene_.tracks.begin(),current_end,[&](const MetricTrack& t){
               const auto& b=t.image_box;
               return vehicle(t) && (t.status!=TrackStatus::Unavailable || t.reason==TrackReason::OutsideRange) &&
                      b.x1<=bearing && bearing<b.x2 && b.y1<box.y2 && box.y1<b.y2;
           })) {
            bool still_far=false;
            if(!measure(calibration_,depth,box,still_far,true) && still_far)continue;
        }
        bool depth_only=false;
        if(recheck==&previous.tracks[i]) {
            const bool lone_vehicle=previous.count==1 && scene_.detector_empty && vehicle(lost);
            const auto* lead=vehicle(lost)?measured_lead(scene_):nullptr;
            if(still_distant(calibration_,depth,lost,lone_vehicle,lead))continue;
            // An empty detector output cannot supply a new car or renew an ID.
            // For one exposure, corroborate the *blocking* depth cell against
            // all 81 central rays and the last single measured moving car.
            const auto& corridor=scene_.corridor;
            if(lone_vehicle && measured_lead(previous)==&previous.tracks[i] &&
               previous.corridor.status==CorridorStatus::DetectedObject &&
               corridor.status==CorridorStatus::UnassociatedObject && corridor.first_obstacle_m &&
               corridor.clear_to_m==*corridor.first_obstacle_m &&
               pose.stamp.source_ns>lost.source_ns && pose.stamp.source_ns-lost.source_ns<=maximum_observation_gap) {
                bool outside=false;
                const auto hit=measure(calibration_,depth,box,outside);
                if(hit && hit->dense && hit->ego.x>=corridor.clear_to_m && hit->ego.x<corridor.clear_to_m+1.) {
                    const auto point=world_point(hit->ego,pose);
                    const double dt=double(pose.stamp.source_ns-lost.source_ns)*1e-9;
                    depth_only=std::hypot(point.x-lost.surface_world_m.x-dt*lost.velocity_world_mps.x,
                                         point.y-lost.surface_world_m.y-dt*lost.velocity_world_mps.y)<=.15;
                }
            }
        }
        const bool outside=corridor_profile_==MetricCorridorProfile::LongStraightFixture &&
            lost.frame==previous.capture.frame && side_checks++<2 &&
            vehicle_outside_straight(calibration_,depth,lost,scene_.corridor);
        lost.status=TrackStatus::Unavailable;
        lost.reason=outside?TrackReason::DepthOutsideCorridor:
            depth_only?TrackReason::DepthConfirmedLoss:TrackReason::Lost;
        scene_.tracks[scene_.count++]=lost;
    }
    if(corridor_profile_==MetricCorridorProfile::WideStraightFixture ||
       corridor_profile_==MetricCorridorProfile::LongStraightFixture)
        mark_coincident_vehicle(scene_,previous,corridor_profile_==MetricCorridorProfile::LongStraightFixture);
    if(corridor_profile_==MetricCorridorProfile::LongStraightFixture)
        mark_duplicate_car_loss(scene_,previous);
    const auto original=side_;
    side_={};
    if(camera_.revision==camera_contract(MetricCameraProfile::Nano960Shadow).revision &&
       corridor_profile_==MetricCorridorProfile::Standard && scene_.count>0 &&
       scene_.status==MetricStatus::Observed && scene_.corridor.status==CorridorStatus::ClearObserved) {
        auto& t=scene_.tracks[0];
        const bool detected=t.status==TrackStatus::PositionOnly && t.reason==TrackReason::NeedObservations;
        // One fresh box can coexist with an unexpired, previously proven
        // side patch. Keep both envelopes intact. Only seed a new proof
        // when both boxes still independently match the original strip.
        const auto& tail=scene_.tracks[1];
        const auto& a=t.image_box;
        const auto& b=tail.image_box;
        const bool overlap=scene_.count==2 && tracks.count==1 && detected &&
            previous.count==1 && previous.detector_empty &&
            previous.tracks[0].reason==TrackReason::ContinuousSideSurface &&
            previous.tracks[0].track_id==tail.track_id && tail.reason==TrackReason::Lost &&
            pose.stamp.source_ns-tail.source_ns<=maximum_observation_gap &&
            a.x1<b.x2 && b.x1<a.x2 && a.y1<b.y2 && b.y1<a.y2 &&
            std::hypot(t.surface_world_m.x-tail.surface_world_m.x,
                       t.surface_world_m.y-tail.surface_world_m.y)<=.25;
        const bool lost=scene_.count==1 && scene_.detector_empty && t.reason==TrackReason::Lost &&
            (previous.count==1 || (previous.count==2 &&
             previous.tracks[1].expires_ns<=pose.stamp.source_ns)) &&
            previous.tracks[0].track_id==t.track_id &&
            pose.stamp.source_ns-t.source_ns<=maximum_observation_gap;
        if(t.observations==2 && scene_.count==1 && previous.count==1) {
            const auto& old=previous.tracks[0];
            const auto& box=old.image_box;
            const bool consecutive=detected && !previous.detector_empty &&
                old.track_id==t.track_id && old.observations==1 &&
                old.status==TrackStatus::PositionOnly && old.reason==TrackReason::NeedObservations &&
                old.frame==previous.capture.frame && old.source_ns<t.source_ns &&
                t.source_ns-old.source_ns<=maximum_observation_gap &&
                a.x1<box.x2 && box.x1<a.x2 && a.y1<box.y2 && box.y1<a.y2 &&
                std::hypot(t.surface_world_m.x-old.surface_world_m.x,
                           t.surface_world_m.y-old.surface_world_m.y)<=.25;
            // A failed check clears both proofs. Empty scenes may only
            // recheck the frozen second detection, never refresh it.
            auto verified=original;
            if((consecutive || lost) && confirm_divider(calibration_,depth,pose,t,
                                                        consecutive?&old:nullptr,verified)) {
                side_=verified;
                if(lost)t.reason=TrackReason::ContinuousSideDivider;
            }
        } else if(t.observations==1)for(const auto profile:{SideProfile::Solid,SideProfile::Stepped}) {
            const auto i=static_cast<unsigned>(profile);
            if(detected && scene_.count==1) {
                side_[i]=side_strip(calibration_,depth,pose,t,profile);
            } else if(overlap && original[i]) {
                const auto retained=side_strip(calibration_,depth,pose,tail,profile);
                const auto fresh=side_strip(calibration_,depth,pose,t,profile);
                if(retained && fresh && same_strip(*original[i],*retained) &&
                   same_strip(*original[i],*fresh) && same_strip(*retained,*fresh))
                    side_[i]=fresh;
            } else if(lost && original[i]) {
                const auto current=side_strip(calibration_,depth,pose,t,profile);
                if(current && same_strip(*original[i],*current)) {
                    t.reason=TrackReason::ContinuousSideSurface;
                    side_[i]=original[i];
                }
            }
        }
    }
    if(scene_.corridor.status==CorridorStatus::UnassociatedObject ||
       scene_.corridor.status==CorridorStatus::InsufficientSupport) {
        scene_.status=MetricStatus::Incomplete;
        scene_.reason=scene_.corridor.status==CorridorStatus::UnassociatedObject?
            MetricReason::UnassociatedObstacle:MetricReason::CorridorSupport;
    }
}

void MetricWorldModel::update_motion(MetricTrack& track,const LocalizationSnapshot& pose,History& history) {
    history.id=track.track_id;
    if(history.size==history.samples.size()) {
        std::move(history.samples.begin()+1,history.samples.end(),history.samples.begin());
        --history.size;
    }
    history.samples[history.size++]={track.source_ns,track.surface_world_m};
    const auto n=history.size;
    track.observations=n;
    track.status=TrackStatus::PositionOnly;
    track.reason=TrackReason::NeedObservations;
    if(n<3)return;

    const auto origin=history.samples[0].ns;
    double t_mean=0;
    MetricPoint mean{};
    for(unsigned i=0;i<n;++i) {
        const auto& sample=history.samples[i];
        t_mean+=double(sample.ns-origin)*1e-9/n;
        mean.x+=sample.point.x/n;mean.y+=sample.point.y/n;
    }
    double variance=0;
    MetricPoint cross{};
    for(unsigned i=0;i<n;++i) {
        const auto& sample=history.samples[i];
        const double delta=double(sample.ns-origin)*1e-9-t_mean;
        variance+=delta*delta;
        cross.x+=delta*(sample.point.x-mean.x);cross.y+=delta*(sample.point.y-mean.y);
    }
    if(variance<.015)return;
    const MetricPoint velocity{cross.x/variance,cross.y/variance};
    if(!std::isfinite(velocity.x) || !std::isfinite(velocity.y) || std::hypot(velocity.x,velocity.y)>30)return;
    MetricPoint residual{};
    for(unsigned i=0;i<n;++i) {
        const auto& sample=history.samples[i];
        const double delta=double(sample.ns-origin)*1e-9-t_mean;
        const double x=sample.point.x-mean.x-velocity.x*delta,y=sample.point.y-mean.y-velocity.y*delta;
        residual.x+=x*x;residual.y+=y*y;
    }
    track.velocity_world_mps=velocity;
    track.velocity_relative_mps=relative_velocity(velocity,pose);
    track.sigma_velocity_mps={.1+std::sqrt(residual.x/((n-2)*variance)),.1+std::sqrt(residual.y/((n-2)*variance))};
    track.status=TrackStatus::PositionVelocity;
    track.reason=TrackReason::None;
}

MetricScene MetricWorldModel::snapshot(std::uint64_t now) const noexcept {
    if(scene_.status==MetricStatus::Unavailable)return scene_;
    auto view=scene_;
    if(now<scene_.admitted_ns || now>=scene_.expires_ns) {
        view.status=MetricStatus::Unavailable;
        view.reason=now<scene_.admitted_ns?MetricReason::BadTime:MetricReason::Expired;
        view.corridor={};
        view.count=0;
        return view;
    }
    const auto end=std::remove_if(view.tracks.begin(),view.tracks.begin()+static_cast<std::ptrdiff_t>(view.count),
        [now](const auto& track){return now>=track.expires_ns;});
    view.count=static_cast<std::size_t>(end-view.tracks.begin());
    return view;
}

std::optional<MetricRelativeTrack> MetricWorldModel::relative(const MetricScene& scene,const MetricTrack& track,
        const LocalizationSnapshot& pose,std::uint64_t now,bool predict) const noexcept {
    if(scene.status==MetricStatus::Unavailable || scene.admitted_ns>now || now>=scene.expires_ns ||
       track.status==TrackStatus::Unavailable || track.frame>scene.capture.frame ||
       track.source_ns>scene.capture.source_ns || now>=track.expires_ns ||
       !pose.valid_at(now) || pose.stamp.epoch!=scene.capture.epoch || pose.stamp.clock!=scene.capture.clock)
        return std::nullopt;
    const bool moving=track.status==TrackStatus::PositionVelocity;
    const bool predicted=moving && predict && now>track.source_ns;
    const double dt=predicted?double(now-track.source_ns)*1e-9:0;
    const auto world=track.surface_world_m;
    const auto velocity=track.velocity_world_mps;
    const auto relative=rotate({world.x+dt*velocity.x-pose.state[0],
        world.y+dt*velocity.y-pose.state[1]},-pose.state[2]);
    const auto pose_uncertainty=pose_sigma(pose);
    const auto heading_uncertainty=std::hypot(relative.x,relative.y)*std::sqrt(std::max(0.,pose.covariance[2][2]));
    auto sigma=track.sigma_position_m;
    sigma.x+=pose_uncertainty+heading_uncertainty+dt*track.sigma_velocity_mps.x;
    sigma.y+=pose_uncertainty+heading_uncertainty+dt*track.sigma_velocity_mps.y;
    return MetricRelativeTrack{relative,
        moving?std::optional<MetricPoint>{relative_velocity(velocity,pose)}:std::nullopt,
        sigma,track.source_ns,track.expires_ns,predicted};
}
} // namespace stratadrive::central
