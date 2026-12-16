#include "localization.hpp"
#include <gtest/gtest.h>
#include <cmath>
#include <limits>

namespace {
using namespace stratadrive::central;
constexpr std::uint64_t ms=1000000, origin=1000*ms;
constexpr double pi=3.14159265358979323846;
constexpr double bias=-.005;

LocalizationFrame sample(unsigned i,double x=0,double y=0,double yaw=0,double speed=0,
                         double accel=0,double yaw_rate=0) {
    const LocalizationStamp stamp{42,7,i+1,origin+i*10*ms};
    LocalizationFrame frame;
    frame.stamp=stamp;
    frame.imu=LocalizationImu{stamp,accel,yaw_rate+bias};
    frame.wheel=LocalizationWheel{stamp,speed};
    if(i%10==0)frame.gnss=LocalizationFix{stamp,x+.4*std::cos(yaw),y+.4*std::sin(yaw)};
    return frame;
}

void initialize(Localization& filter,double yaw=0) {
    ASSERT_TRUE(filter.start_session(42,7,origin));
    for(unsigned i=0;i<=130;++i)filter.step(sample(i,0,0,yaw));
}

TEST(Localization, FlatRoadIntegratesRateNoiseAndRetainsBiasUncertainty) {
    for(bool flat:{false,true}) {
        Localization filter({0,.4,0,true,flat});
        initialize(filter);
        const auto prior=filter.step(sample(131));
        const auto next=filter.step(sample(132));
        ASSERT_EQ(next.status,LocalizationStatus::Valid);
        const auto& p=prior.covariance;
        constexpr auto dt=.01;
        const auto yaw=p[2][2]-dt*(p[4][2]+p[2][4])+dt*dt*p[4][4];
        EXPECT_NEAR(next.covariance[2][2],yaw+.003*.003*dt*(flat?dt:1.),1.e-16);
        EXPECT_NEAR(next.covariance[4][4],p[4][4]+(flat?0.:.00000004*dt),1.e-16);
        EXPECT_GT(next.covariance[4][4],0.);
        EXPECT_NEAR(next.state[4],bias,1.e-12);
    }
}

TEST(Localization, FlatLaneUsesOnlyPlausibleSimultaneousFreeWheelMeasurements) {
    const auto observe=[](double driven,std::optional<double> front,double acceleration=0.) {
        Localization filter({0,.4,0,true,true});
        initialize(filter);
        auto input=sample(131,0,0,0,driven,acceleration);
        input.wheel->front_mps=front;
        return filter.step(input);
    };
    EXPECT_EQ(observe(15.,14.8).state,observe(14.8,std::nullopt).state);
    for(double out:{0.,13.,15.1})
        EXPECT_EQ(observe(15.,out).state,observe(15.,std::nullopt).state);
    for(double invalid:{std::numeric_limits<double>::quiet_NaN(),17.}) {
        EXPECT_EQ(observe(invalid,15.).reason,LocalizationReason::Range);
        EXPECT_EQ(observe(15.,invalid).reason,LocalizationReason::Range);
    }
    EXPECT_EQ(observe(15.,14.8,-6.).state,observe(15.,std::nullopt,-6.).state);
    Localization legacy({0,.4,0,true,false});
    initialize(legacy);
    auto input=sample(131);
    input.wheel->front_mps=0.;
    EXPECT_EQ(legacy.step(input).reason,LocalizationReason::Range);
}

TEST(Localization, StationaryInitializationUsesUniqueFixesAndLeverArm) {
    Localization filter({pi/2,.4,0});
    ASSERT_TRUE(filter.start_session(42,7,origin));
    for(unsigned i=0;i<120;++i) {
        auto input=sample(i,3,-2,pi/2);
        if(i==2)input.imu->ax_mps2=2000000; // simulator first derivative transient
        EXPECT_EQ(filter.step(input).status,LocalizationStatus::Initializing);
    }
    const auto result=filter.step(sample(120,3,-2,pi/2));
    EXPECT_EQ(result.status,LocalizationStatus::Valid);
    EXPECT_NEAR(result.state[0],3,1e-12);
    EXPECT_NEAR(result.state[1],-2,1e-12);
    EXPECT_NEAR(result.state[2],pi/2,1e-12);
    EXPECT_NEAR(result.state[4],bias,1e-12);
    EXPECT_TRUE(filter.at_frame(result.stamp.frame,result.stamp.source_ns));
    EXPECT_FALSE(filter.at_frame(result.stamp.frame,result.stamp.source_ns+1));
}

TEST(Localization, AnalyticStraightAndCircularMotionWithYawWrapping) {
    for(const double turn:{0.,.20,-.20}) {
        SCOPED_TRACE(turn);
        const double initial=pi-.04;
        Localization filter({initial,.4,0});
        initialize(filter,initial);
        double x=0,y=0,yaw=initial,speed=0;
        LocalizationSnapshot result;
        for(unsigned i=131;i<=530;++i) {
            constexpr double dt=.01;
            const double accel=i<230?.7:0;
            const double rate=i<230?0:turn;
            const double next_yaw=yaw+rate*dt;
            if(rate!=0) {
                const double radius=speed/rate;
                x+=radius*(std::sin(next_yaw)-std::sin(yaw));
                y+=radius*(std::cos(yaw)-std::cos(next_yaw));
            } else {
                const double distance=speed*dt+.5*accel*dt*dt;
                x+=distance*std::cos(yaw);
                y+=distance*std::sin(yaw);
            }
            yaw=next_yaw;
            speed+=accel*dt;
            result=filter.step(sample(i,x,y,yaw,speed,accel,rate));
            ASSERT_EQ(result.status,LocalizationStatus::Valid);
            // Independent Cholesky check of positive definiteness.
            std::array<std::array<double,5>,5> lower{};
            for(std::size_t a=0;a<5;++a)for(std::size_t b=0;b<=a;++b) {
                double residual=result.covariance[a][b];
                EXPECT_DOUBLE_EQ(residual,result.covariance[b][a]);
                for(std::size_t k=0;k<b;++k)residual-=lower[a][k]*lower[b][k];
                if(a==b) {ASSERT_GT(residual,0);lower[a][b]=std::sqrt(residual);}
                else lower[a][b]=residual/lower[b][b];
            }
        }
        EXPECT_NEAR(result.state[0],x,.01);
        EXPECT_NEAR(result.state[1],y,.01);
        EXPECT_NEAR(std::remainder(result.state[2]-yaw,2*pi),0,.01);
        EXPECT_NEAR(result.state[3],speed,.01);
        EXPECT_LE(std::abs(result.state[2]),pi);
        EXPECT_FALSE(filter.at_frame(131,origin+1300*ms));
    }
}

TEST(Localization, InnovationGateKeepsOriginalFixAndEnforcesExactAgeBoundaries) {
    Localization filter({0,.4,0});
    initialize(filter);
    const auto fixed=origin+1300*ms;
    for(unsigned i=131;i<=155;++i) {
        auto input=sample(i);
        if(input.gnss)input.gnss->x_m+=8;
        const auto& output=filter.step(input);
        EXPECT_EQ(output.gnss_ns,fixed);
        if(i==140) {
            ASSERT_TRUE(output.gnss_nis);
            EXPECT_GT(*output.gnss_nis,9.21);
            EXPECT_EQ(output.reason,LocalizationReason::GnssOutlier);
        }
        const auto status=i<145?LocalizationStatus::Valid:i<155?LocalizationStatus::Degraded:LocalizationStatus::Unavailable;
        EXPECT_EQ(output.status,status);
        EXPECT_NEAR(output.state[0],0,1e-12);
        if(i==144) {
            EXPECT_TRUE(output.valid_at(fixed+150*ms-1));
            EXPECT_FALSE(output.valid_at(fixed+150*ms));
        }
    }
    EXPECT_EQ(filter.step(sample(156)).status,LocalizationStatus::Unavailable);
    EXPECT_FALSE(filter.start_session(42,7,origin+2000*ms));
    EXPECT_TRUE(filter.start_session(43,7,origin+2000*ms));
}

TEST(Localization, ImuAndWheelExpiryRejectOnlyAfterTheirInclusiveBoundary) {
    for (const bool imu:{true,false}) {
        Localization filter({0,.4,0});
        initialize(filter);
        const unsigned boundary=imu?2:3;
        for(unsigned j=1;j<=boundary+1;++j) {
            auto input=sample(130+j);
            if(imu)input.imu.reset();else input.wheel.reset();
            const auto& output=filter.step(input);
            EXPECT_EQ(output.status,j<=boundary?LocalizationStatus::Valid:LocalizationStatus::Unavailable);
            if(j==boundary) {
                EXPECT_TRUE(output.valid_at(input.stamp.source_ns));
                EXPECT_FALSE(output.valid_at(input.stamp.source_ns+1));
            }
        }
        EXPECT_EQ(filter.step(sample(140)).reason,imu?LocalizationReason::ImuAge:LocalizationReason::WheelAge);
    }
}

TEST(Localization, IndependentTwentyHertzFixRecoversAfterOneRejectedSample) {
    Localization filter({0,.4,0});
    initialize(filter);
    const auto last_accepted=origin+1300*ms;
    for(unsigned i=131;i<=140;++i) {
        auto input=sample(i);
        if(i==135)input.gnss=LocalizationFix{input.stamp,8.4,0};
        const auto& output=filter.step(input);
        EXPECT_TRUE(output.valid_at(input.stamp.source_ns));
        EXPECT_EQ(output.gnss_ns,i<140?last_accepted:input.stamp.source_ns);
        if(i==135) {
            EXPECT_EQ(output.reason,LocalizationReason::GnssOutlier);
        }
    }
    for(unsigned i=141;i<=165;++i) {
        auto input=sample(i);
        input.gnss.reset();
        const auto& output=filter.step(input);
        EXPECT_EQ(output.status,i<155?LocalizationStatus::Valid:
                     i<165?LocalizationStatus::Degraded:LocalizationStatus::Unavailable);
        EXPECT_EQ(output.gnss_ns,origin+1400*ms);
    }
}

TEST(Localization, RejectsClockEpochReplayReversedTimeAndNonFiniteInput) {
    for(unsigned fault=0;fault<5;++fault) {
        Localization filter({0,.4,0});
        initialize(filter);
        auto input=sample(131);
        auto expected=LocalizationReason::Identity;
        if(fault==0)input.stamp.clock=8;
        if(fault==1)input.stamp.epoch=41;
        if(fault==2)input.wheel->stamp=sample(130).stamp;
        if(fault==3) {
            input=sample(129);
            expected=LocalizationReason::Order;
        }
        if(fault==4) {
            input.imu->ax_mps2=std::numeric_limits<double>::quiet_NaN();
            expected=LocalizationReason::Range;
        }
        const auto& output=filter.step(input);
        EXPECT_EQ(output.status,LocalizationStatus::Unavailable);
        EXPECT_EQ(output.reason,expected);
        EXPECT_FALSE(output.valid_at(origin+1310*ms));
    }
}
TEST(Localization, DryBrakingCalibrationCorrectsRearSlipWithoutChangingDeadlines) {
    Localization baseline({0,.4,0}), calibrated({0,.4,0,true});
    initialize(baseline);
    initialize(calibrated);
    double x=0.,speed=0.;
    LocalizationSnapshot before,after;
    for(unsigned i=131;i<=1330;++i) {
        const double a=i<=1130?1.:-2.;
        x+=speed*.01+.5*a*.0001;
        speed+=a*.01;
        auto frame=sample(i,x,0,0,speed*(a<0?.97:1.),a);
        before=baseline.step(frame);
        after=calibrated.step(frame);
        if(a>=0){EXPECT_EQ(before.state,after.state);}
        ASSERT_EQ(after.status,LocalizationStatus::Valid);
    }
    EXPECT_LT(before.state[3],speed-.15);
    EXPECT_NEAR(after.state[3],speed,.02);
    EXPECT_NEAR(after.state[0],x,.04);
    for(unsigned i=1331;i<=1345;++i) {
        auto frame=sample(i,x+100,0,0,speed*.97,-2.);
        const auto estimate=calibrated.step(frame);
        if(i==1340){EXPECT_EQ(estimate.reason,LocalizationReason::GnssOutlier);}
        if(i==1345) {
            EXPECT_EQ(estimate.reason,LocalizationReason::GnssAge);
            EXPECT_FALSE(estimate.valid_at(frame.stamp.source_ns));
        }
    }
}
TEST(Localization, BrakingCalibrationDoesNotRepairInvalidOrMissingWheelSamples) {
    for(bool omit:{false,true}) {
        Localization loc({0,.4,0,true});
        initialize(loc);
        for(unsigned i=131;i<=134;++i) {
            auto frame=sample(i,0,0,0,12.,-2.);
            if(omit)frame.wheel.reset();
            const auto result=loc.step(frame);
            if(!omit || i==134) {
                EXPECT_EQ(result.status,LocalizationStatus::Unavailable);
                EXPECT_EQ(result.reason,omit?LocalizationReason::WheelAge:LocalizationReason::Range);
            }
        }
    }
}
} // namespace
