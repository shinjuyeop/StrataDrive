#include "localization.hpp"
#include <algorithm>
#include <cmath>
#include <stdexcept>

namespace stratadrive::central {
namespace {
using Time=std::uint64_t;
using Matrix=std::array<std::array<double,5>,5>;
constexpr double pi=3.14159265358979323846;
constexpr Time ms=1000000;
constexpr Time imu_age=20*ms, wheel_age=30*ms, fix_age=150*ms, fix_limit=250*ms;
constexpr double fix_variance=.10*.10, wheel_variance=.05*.05;
constexpr double yaw_variance=(pi/180)*(pi/180);

bool fresh(Time source,Time now,Time bound) noexcept {
    return source && source<=now && now-source<=bound;
}
double angle(double value) noexcept { return std::remainder(value,2*pi); }
bool equal(const LocalizationStamp& a,const LocalizationStamp& b) noexcept {
    return a.epoch==b.epoch && a.clock==b.clock && a.frame==b.frame && a.source_ns==b.source_ns;
}
template<class Sample>
bool aligned(const std::optional<Sample>& value,const LocalizationStamp& frame) noexcept {
    return !value || equal(value->stamp,frame);
}
Matrix identity() noexcept {
    Matrix result{};
    for(std::size_t i=0;i<result.size();++i)result[i][i]=1.;
    return result;
}
Matrix transform_covariance(const Matrix& f,const Matrix& p) noexcept {
    Matrix fp{}, result{};
    for(std::size_t i=0;i<5;++i)
        for(std::size_t j=0;j<5;++j)
            for(std::size_t k=0;k<5;++k)fp[i][j]+=f[i][k]*p[k][j];
    for(std::size_t i=0;i<5;++i)
        for(std::size_t j=i;j<5;++j) {
            for(std::size_t k=0;k<5;++k)result[i][j]+=fp[i][k]*f[j][k];
            result[j][i]=result[i][j];
        }
    return result;
}
template<std::size_t N>
using ObservationMatrix=std::array<std::array<double,5>,N>;
template<std::size_t N>
ObservationMatrix<N> covariance_projection(const ObservationMatrix<N>& h,const Matrix& p) noexcept {
    ObservationMatrix<N> hp{};
    for(std::size_t i=0;i<N;++i)
        for(std::size_t j=0;j<5;++j)
            for(std::size_t k=0;k<5;++k)hp[i][j]+=h[i][k]*p[k][j];
    return hp;
}
template<std::size_t N>
void correct(LocalizationSnapshot& estimate,const ObservationMatrix<N>& h,const ObservationMatrix<N>& gain,
             const std::array<double,N>& residual,double variance) noexcept {
    Matrix a=identity();
    for(std::size_t i=0;i<5;++i)
        for(std::size_t k=0;k<N;++k) {
            estimate.state[i]+=gain[k][i]*residual[k];
            for(std::size_t j=0;j<5;++j)a[i][j]-=gain[k][i]*h[k][j];
        }
    estimate.state[2]=angle(estimate.state[2]);
    // Joseph form with independent observation noise.
    auto& p=estimate.covariance;
    p=transform_covariance(a,p);
    for(std::size_t i=0;i<5;++i)
        for(std::size_t j=i;j<5;++j) {
            for(std::size_t k=0;k<N;++k)p[i][j]+=variance*gain[k][i]*gain[k][j];
            p[j][i]=p[i][j];
        }
}
} // namespace

bool LocalizationSnapshot::valid_at(Time now) const noexcept {
    return status==LocalizationStatus::Valid && fresh(stamp.source_ns,now,wheel_age) &&
        fresh(imu_ns,now,imu_age) && fresh(wheel_ns,now,wheel_age) && fresh(gnss_ns,now,fix_age-1);
}

Localization::Localization(LocalizationConfig config):config_(config) {
    if(!std::isfinite(config.initial_yaw_rad) || std::abs(config.initial_yaw_rad)>pi ||
        !std::isfinite(config.antenna_x_m) || !std::isfinite(config.antenna_y_m) ||
        std::hypot(config.antenna_x_m,config.antenna_y_m)>3.)
        throw std::invalid_argument("localization calibration");
}

bool Localization::start_session(std::uint32_t epoch,Time clock,Time enable_ns) noexcept {
    if(epoch<=latest_.stamp.epoch || !clock || !enable_ns ||
        (clock==latest_.stamp.clock && enable_ns<latest_.stamp.source_ns))return false;
    enable_=enable_ns;
    latest_={};
    latest_.stamp={epoch,clock,0,enable_ns};
    history_={};
    imu_.reset();
    fix_sum_={};
    bias_sum_=filtered_acceleration_=0;
    fixes_=gyro_count_=0;
    initialized_=false;
    failure_.reset();
    return true;
}

const LocalizationSnapshot* Localization::at_frame(Time frame,Time source_ns) const noexcept {
    const auto& sample=history_[frame%kHistory];
    return frame && sample.stamp.frame==frame && sample.stamp.source_ns==source_ns &&
        sample.valid_at(source_ns)?&sample:nullptr;
}

const LocalizationSnapshot& Localization::fail(LocalizationReason reason) noexcept {
    if(!failure_)failure_=reason;
    latest_.status=LocalizationStatus::Unavailable;
    latest_.reason=*failure_;
    return latest_;
}

void Localization::initialize(const LocalizationFrame& frame) noexcept {
    constexpr unsigned required_fixes=10;
    constexpr unsigned required_gyro=80;
    if(!frame.imu || !frame.wheel || std::abs(frame.wheel->speed_mps)>.02) {
        fixes_=gyro_count_=0;
        fix_sum_={};
        bias_sum_=0;
        return;
    }
    ++gyro_count_;
    bias_sum_+=frame.imu->yaw_rate_rad_s;
    if(frame.gnss) {
        ++fixes_;
        fix_sum_[0]+=frame.gnss->x_m;
        fix_sum_[1]+=frame.gnss->y_m;
    }
    if(fixes_<required_fixes || gyro_count_<required_gyro)return;
    const double yaw=config_.initial_yaw_rad, c=std::cos(yaw),s=std::sin(yaw);
    const double bias=bias_sum_/gyro_count_;
    latest_.state={fix_sum_[0]/fixes_-c*config_.antenna_x_m+s*config_.antenna_y_m,
        fix_sum_[1]/fixes_-s*config_.antenna_x_m-c*config_.antenna_y_m,yaw,0,bias};
    latest_.covariance[0][0]=latest_.covariance[1][1]=fix_variance/fixes_;
    latest_.covariance[2][2]=yaw_variance;
    latest_.covariance[3][3]=wheel_variance;
    latest_.covariance[4][4]=.003*.003/gyro_count_;
    initialized_=true;
}

void Localization::predict(double dt) noexcept {
    auto& state=latest_.state;
    const double yaw_delta=(imu_->yaw_rate_rad_s-state[4])*dt;
    const double yaw_mid=state[2]+.5*yaw_delta;
    const double c=std::cos(yaw_mid),s=std::sin(yaw_mid);
    const double distance=(state[3]+.5*imu_->ax_mps2*dt)*dt;
    state[0]+=distance*c;
    state[1]+=distance*s;
    state[2]=angle(state[2]+yaw_delta);
    state[3]+=imu_->ax_mps2*dt;
    auto f=identity();
    f[0][2]=-distance*s; f[0][3]=dt*c; f[0][4]=.5*distance*s*dt;
    f[1][2]=distance*c; f[1][3]=dt*s; f[1][4]=-.5*distance*c*dt;
    f[2][4]=-dt;
    latest_.covariance=transform_covariance(f,latest_.covariance);
    // The registered flat-road IMU samples independent angular rate noise
    // (0.003 rad/s per sample) and a constant run bias. Integrated white
    // rate error contributes sigma^2 * dt^2. The unknown bias retains its
    // calibration covariance and is still estimated from moving fixes.
    const std::array<double,5> process_variance{.0004,.0004,
        config_.carla_flat60 && latest_.imu_ns==latest_.stamp.source_ns ? .003*.003*dt : .000009,
        .01,config_.carla_flat60 ? 0. : .00000004};
    for(std::size_t i=0;i<5;++i)latest_.covariance[i][i]+=process_variance[i]*dt;
}

void Localization::update_wheel(double speed) noexcept {
    const ObservationMatrix<1> h{{{0,0,0,1,0}}};
    auto gain=covariance_projection(h,latest_.covariance);
    const double innovation_variance=gain[0][3]+wheel_variance;
    for(auto& value:gain[0])value/=innovation_variance;
    correct(latest_,h,gain,{speed-latest_.state[3]},wheel_variance);
}

bool Localization::update_fix(const LocalizationFix& fix) noexcept {
    const auto& state=latest_.state;
    const double c=std::cos(state[2]),s=std::sin(state[2]);
    const double x=c*config_.antenna_x_m-s*config_.antenna_y_m;
    const double y=s*config_.antenna_x_m+c*config_.antenna_y_m;
    const ObservationMatrix<2> h{{{1,0,-y,0,0},{0,1,x,0,0}}};
    const auto hp=covariance_projection(h,latest_.covariance);
    const double a=hp[0][0]-hp[0][2]*y+fix_variance;
    const double b=hp[0][1]+hp[0][2]*x;
    const double d=hp[1][1]+hp[1][2]*x+fix_variance;
    const double determinant=a*d-b*b;
    if(!std::isfinite(determinant) || determinant<=0)return false;
    const std::array<double,2> residual{fix.x_m-state[0]-x,fix.y_m-state[1]-y};
    const double u=(d*residual[0]-b*residual[1])/determinant;
    const double v=(a*residual[1]-b*residual[0])/determinant;
    const double nis=residual[0]*u+residual[1]*v;
    if(!std::isfinite(nis))return false;
    latest_.gnss_nis=nis;
    if(nis>9.21)return true;
    ObservationMatrix<2> gain{};
    for(std::size_t i=0;i<5;++i) {
        gain[0][i]=(d*hp[0][i]-b*hp[1][i])/determinant;
        gain[1][i]=(a*hp[1][i]-b*hp[0][i])/determinant;
    }
    correct(latest_,h,gain,residual,fix_variance);
    latest_.gnss_ns=fix.stamp.source_ns;
    return true;
}

const LocalizationSnapshot& Localization::step(const LocalizationFrame& frame) noexcept {
    const auto& stamp=frame.stamp;
    const auto prior=latest_.stamp;
    latest_.gnss_nis.reset();
    if(!enable_ || stamp.epoch!=prior.epoch || stamp.clock!=prior.clock ||
        !aligned(frame.imu,stamp) || !aligned(frame.gnss,stamp) || !aligned(frame.wheel,stamp))
        return fail(LocalizationReason::Identity);
    if(!stamp.frame || stamp.source_ns<enable_ || (prior.frame &&
        (stamp.frame!=prior.frame+1 || stamp.source_ns<=prior.source_ns ||
         stamp.source_ns-prior.source_ns<10*ms-1 || stamp.source_ns-prior.source_ns>10*ms+1)))
        return fail(LocalizationReason::Order);
    latest_.stamp=stamp;
    if(failure_)return latest_;
    if(stamp.source_ns-enable_<250*ms)return latest_;
    if((frame.imu && (!std::isfinite(frame.imu->ax_mps2) || std::abs(frame.imu->ax_mps2)>20 ||
                      !std::isfinite(frame.imu->yaw_rate_rad_s) || std::abs(frame.imu->yaw_rate_rad_s)>1)) ||
       (frame.wheel && (!std::isfinite(frame.wheel->speed_mps) || std::abs(frame.wheel->speed_mps)>(config_.carla_flat60?60.:40.)/3.6 ||
            (frame.wheel->front_mps && (!config_.carla_flat60 || !std::isfinite(*frame.wheel->front_mps) ||
                                        std::abs(*frame.wheel->front_mps)>60./3.6)))) ||
       (frame.gnss && (!std::isfinite(frame.gnss->x_m) || !std::isfinite(frame.gnss->y_m) ||
                       std::hypot(frame.gnss->x_m,frame.gnss->y_m)>1e6)))
        return fail(LocalizationReason::Range);
    if(frame.imu) { imu_=frame.imu;latest_.imu_ns=stamp.source_ns; }
    if(frame.wheel)latest_.wheel_ns=stamp.source_ns;
    if(!initialized_) {
        latest_.reason=LocalizationReason::StationarySamples;
        if(frame.gnss)latest_.gnss_ns=stamp.source_ns;
        initialize(frame);
        if(!initialized_)return latest_;
    } else {
        if(!fresh(latest_.imu_ns,stamp.source_ns,imu_age))return fail(LocalizationReason::ImuAge);
        if(!fresh(latest_.wheel_ns,stamp.source_ns,wheel_age))return fail(LocalizationReason::WheelAge);
        const double dt=double(stamp.source_ns-prior.source_ns)*1e-9;
        predict(dt);
        if(config_.compensate_braking_slip && frame.imu) {
            // A rear wheel rolls more slowly than the body under braking.
            // Filter the longitudinal IMU over the wheel transient. Never
            // substitute a missing source or modify a sensor clock.
            filtered_acceleration_+=dt/(.08+dt)*(frame.imu->ax_mps2-filtered_acceleration_);
        }
        if(frame.wheel) {
            const double measured=frame.wheel->speed_mps;
            double slip=0;
            if(config_.compensate_braking_slip && frame.imu && measured>0 && filtered_acceleration_<-.5)
                slip=std::min(.04,-.015*filtered_acceleration_);
            // On the straight dry road the rear axle can spin faster under
            // propulsion. Use the co-sampled free axle only within the same
            // 4% slip envelope. Keep the original rear signal for the speed
            // controller and the calibrated braking observation on decel.
            const auto front=frame.wheel->front_mps;
            const bool rolling=front && frame.imu && filtered_acceleration_>=-.5 &&
                measured>0 && *front>=.96*measured && *front<measured;
            update_wheel(rolling?*front:measured/(1.-slip));
        }
        if(frame.gnss && !update_fix(*frame.gnss))return fail(LocalizationReason::Numeric);
    }
    latest_.yaw_rate_rad_s=imu_->yaw_rate_rad_s-latest_.state[4];
    if(!std::all_of(latest_.state.begin(),latest_.state.end(),[](double v){ return std::isfinite(v); }))
        return fail(LocalizationReason::Numeric);
    const auto& p=latest_.covariance;
    for(std::size_t i=0;i<5;++i) {
        if(p[i][i]<0 || !std::all_of(p[i].begin(),p[i].end(),[](double v){return std::isfinite(v);}))
            return fail(LocalizationReason::Numeric);
    }
    const double position_variance=.5*(p[0][0]+p[1][1]+std::hypot(p[0][0]-p[1][1],2*p[0][1]));
    if(position_variance>.30*.30 || p[2][2]>9*yaw_variance || std::abs(latest_.state[4])>.02)
        return fail(LocalizationReason::Uncertainty);
    const auto age=stamp.source_ns-latest_.gnss_ns;
    if(age>=fix_limit)return fail(LocalizationReason::GnssAge);
    latest_.status=age>=fix_age?LocalizationStatus::Degraded:LocalizationStatus::Valid;
    latest_.reason=age>=fix_age?LocalizationReason::GnssAge:
        latest_.gnss_nis && *latest_.gnss_nis>9.21?LocalizationReason::GnssOutlier:LocalizationReason::None;
    if(latest_.status==LocalizationStatus::Valid)history_[stamp.frame%kHistory]=latest_;
    return latest_;
}

} // namespace stratadrive::central
