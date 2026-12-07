#include "wall_rig.hpp"
#include <gtest/gtest.h>
using namespace stratadrive;
using namespace m7_functional;
namespace {
constexpr Time wall=1000000000000ULL,model=1000000000ULL;
m7_external::CarlaWork frame(unsigned i,Time source);
TEST(M7CarlaClock, EnduranceRequiresFiveMsAndSupportedDependencyPolicy) {
    for(const unsigned seconds:{1U,29U,31U,301U})
        EXPECT_THROW((WallRig{{1,42,7},99,wall,model,5*ms,30*ms,seconds}),std::runtime_error);
    EXPECT_THROW((WallRig{{1,42,7},99,wall,0,5*ms,30*ms,30}),std::runtime_error);
    EXPECT_THROW((WallRig{{1,42,7},99,wall,model,10*ms,30*ms,30}),std::runtime_error);
    EXPECT_THROW((WallRig{{1,42,7},99,wall,model,5*ms,40*ms,30}),std::runtime_error);
    WallRig original({1,42,7},99,wall,model,5*ms);
    EXPECT_THROW(original.service(wall+30001*ms),std::runtime_error);
}
TEST(M7CarlaClock, EnduranceHorizonRetainsMissingInputProtection) {
    for(const unsigned seconds:{30U,300U})for(const Time hv:{30*ms,50*ms}) {
        WallRig rig({1,42,7},99,wall,model,5*ms,hv,seconds);
        ASSERT_NO_THROW(rig.request_profile({{3500,1,.02,0,false},{4500,-.3,0,0,false},{6500,0,0,.5,true}}));
        WallReport r;
        for(unsigned i=1;i<=1000;++i) {
            std::optional<WallReceipt> receipt;
            if(i==13 || i==23) {
                const unsigned index=i==13?1:2;
                auto c=frame(index,wall+(i-1)*ms);auto& w=c.work;
                w.begin=model+(index-1)*5*ms;w.end=w.begin+5*ms;w.oldest=w.begin;
                w.dt=double(.005f*(1.f/320.f));w.wheel={0,{7,99+index,w.begin},w.begin};
                c.applied=c.oldest=c.acquired_begin-ms;
                receipt=WallReceipt{{99,w.frame,c.acquired_begin,{0,0,0,0}},w,wall_domain,c};
            }
            r=rig.service(wall+i*ms+60000,receipt);
        }
        ASSERT_TRUE(r.failed);EXPECT_FALSE(r.native.armed);EXPECT_EQ(r.native.credit_mask,0U);
        const auto selected=r.protected_at;
        ASSERT_NO_THROW(r=rig.service(wall+((seconds+5)*1000-1)*ms));
        EXPECT_TRUE(r.failed);EXPECT_EQ(r.protected_at,selected);EXPECT_FALSE(r.native.armed);
        EXPECT_THROW(rig.service(wall+((seconds+5)*1000+1)*ms),std::runtime_error);
    }
}
m7_external::CarlaWork frame(unsigned i,Time source) {
    m7_external::CarlaWork c;
    auto& w=c.work;w.frame=100+i;w.begin=model+(i-1)*10*ms;w.end=model+i*10*ms;w.oldest=w.begin;
    w.dt=double(.01f*(1.f/320.f));w.wheel={0,{7,99+i,w.begin},w.begin};
    c.applied=source-9*ms;c.acquired_begin=source;c.acquired_end=source+1000;c.oldest=c.applied;
    return c;
}
TEST(M7CarlaClock, ModelDtAndWallAcquisitionRemainDistinctAndCached) {
    m7_external::ActuatorElectrical m(wall,42,m7_external::PlantExecution::CarlaObservedWork,model);
    std::array<std::optional<simulation::OwnerActuation>,5> outputs{};
    for(unsigned i=1;i<=55;++i) {
        ASSERT_TRUE(m.advance_actuators(wall+i*ms,{},outputs,0));
        if(i==13 || i==34) {
            auto c=frame(i==13?1:2,wall+(i-1)*ms);
            ASSERT_TRUE(m.settle_carla_frame(c))<<m.error();
        }
        if(i>=13) {
            ASSERT_TRUE(m.sensors()->power);
            const auto acquired=wall+(i<34?12:33)*ms;
            EXPECT_EQ(m.sensors()->power->identity.source_time_ns,acquired);
            EXPECT_EQ(m.sensors()->drive.hv->identity.source_time_ns,acquired);
            EXPECT_EQ(m.sensors()->battery.soc->identity.source_time_ns,acquired);
            EXPECT_EQ(m.electrical_time(),model+(i<34?10:20)*ms);
        }
    }
}
TEST(M7CarlaClock, RejectsFutureReplayedAndMixedClockReceipts) {
    for(unsigned fault=0;fault<5;++fault) {
        m7_external::ActuatorElectrical m(wall,42,m7_external::PlantExecution::CarlaObservedWork,model);
        std::array<std::optional<simulation::OwnerActuation>,5> outputs{};
        for(unsigned i=1;i<=12;++i)ASSERT_TRUE(m.advance_actuators(wall+i*ms,{},outputs,0));
        auto c=frame(1,wall+10*ms);
        if(fault==0)c.acquired_end=wall+13*ms;
        if(fault==1)c.work.begin=wall;
        if(fault==2)c.oldest=c.applied+1;
        if(fault==3)c.work.oldest=c.work.begin-1;
        if(fault==4){ASSERT_TRUE(m.settle_carla_frame(c));}
        EXPECT_FALSE(m.settle_carla_frame(c));EXPECT_FALSE(m.electrical_ok());
        EXPECT_TRUE(m.advance_actuators(wall+13*ms,{},outputs,0,true));
    }
}
TEST(M7CarlaClock, OnlyFreshOpenAndDischargeCanCrossAQualifiedHandoverBeforeRelease) {
    for(unsigned example=0;example<4;++example) {
        m7_external::ActuatorElectrical plant(wall,42,m7_external::PlantExecution::CarlaObservedWork,model);
        std::array<std::optional<simulation::OwnerActuation>,5> outputs{};
        ASSERT_TRUE(plant.advance_actuators(wall+ms,{},outputs,42,true));
        if(example!=1) { ASSERT_TRUE(plant.prepare_wall_rejoin(42,43)); }
        simulation::OwnerActuation command;
        command.epoch=example==3?44:43;
        command.source_ns=wall+2*ms;
        command.coils=power::CoilCommand{{example==2,false,false},true};
        outputs[4]=command;
        EXPECT_EQ(plant.advance_actuators(wall+2*ms,{},outputs,0),example==0);
        if(example==0) {
            EXPECT_EQ(plant.applied_coil_source(),command.source_ns);
            EXPECT_FALSE(plant.applied_coils().close.positive);
            EXPECT_TRUE(plant.applied_coils().discharge_bus);
        }
    }
}
TEST(M7CarlaClock, TerminalPowerNeedsDistinctProtectedReceiptsOrHoldsClosed) {
    for(const bool lose_measurement:{false,true}) {
        m7_external::ActuatorElectrical plant(wall,42,m7_external::PlantExecution::CarlaObservedWork,model);
        std::array<std::optional<simulation::OwnerActuation>,5> outputs{};
        power::CoilCommand applied{};
        Time coil_source=0;
        const unsigned takeover=1510;
        for(unsigned i=1;i<=2700;++i) {
            const auto now=wall+i*ms;
            if(i<takeover) {
                simulation::OwnerActuation command;
                command.epoch=42;command.source_ns=now;
                command.coils=power::CoilCommand{{i>1300,true,i<=1300},false};
                outputs[4]=command;
            }
            if(i==takeover) {
                ASSERT_GT(*plant.sensors()->power->bus_voltage_v,390);
                ASSERT_TRUE(plant.begin_protected_power(now));
            }
            ASSERT_TRUE(plant.advance_actuators(now,{},outputs,i<takeover?42:0,i>=takeover))<<plant.error();
            if(i%10==0) {
                auto c=frame(i/10,now-ms);
                c.coils=applied;
                c.coil_source=coil_source;
                const auto readback=i>=takeover && (!lose_measurement || i==takeover+20)?c.applied:0;
                ASSERT_TRUE(plant.settle_carla_frame(c,readback))<<plant.error();
                applied=plant.applied_coils();
                coil_source=plant.applied_coil_source();
            }
        }
        ASSERT_TRUE(plant.terminal_power());
        EXPECT_TRUE(plant.terminal_power()->inhibit_drive);
        EXPECT_EQ(plant.terminal_power()->shutdown_blocked,lose_measurement);
        EXPECT_EQ(plant.terminal_power()->phase,lose_measurement?vecu::PowerPhase::WaitCurrent:vecu::PowerPhase::Off);
        EXPECT_EQ(plant.sensors()->power->contactors->positive,lose_measurement);
        EXPECT_EQ(plant.sensors()->power->contactors->negative,lose_measurement);
        EXPECT_EQ(*plant.sensors()->power->bus_voltage_v>30,lose_measurement);
    }
}
TEST(M7CarlaClock, NoElectricalAcquisitionWithoutCompletedPhysics) {
    m7_external::ActuatorElectrical m(wall,42,m7_external::PlantExecution::CarlaObservedWork,model);
    std::array<std::optional<simulation::OwnerActuation>,5> outputs{};
    for(unsigned i=1;i<=300;++i) {
        ASSERT_TRUE(m.advance_actuators(wall+i*ms,{},outputs,0,true));
        EXPECT_FALSE(m.sensors()->power);EXPECT_FALSE(m.sensors()->drive.hv);
        EXPECT_EQ(m.electrical_time(),model);EXPECT_EQ(m.electrical_acquisition(),0U);
    }
}
TEST(M7CarlaClock, NativeUsesOriginalAcquisitionInsteadOfModelTimestamp) {
    WallRig rig({1,42,7},99,wall,model);WallReport r;
    for(unsigned i=1;i<=100;++i) {
        std::optional<WallReceipt> receipt;
        if(i%10==1 && i>10) {
            auto c=frame(i/10,wall+(i-1)*ms);
            receipt=WallReceipt{{99,c.work.frame,c.acquired_begin,{0,0,0,0}},c.work,wall_domain,c};
        }
        r=rig.service(wall+i*ms,receipt);
        if(receipt){EXPECT_EQ(r.native.sensor_wheel->source,receipt->carla->acquired_begin);}
        ASSERT_FALSE(r.failed)<<i<<' '<<r.reason;
    }
    EXPECT_EQ(r.native.release_mask,255U);
    EXPECT_LT(r.native.electrical->end,wall);EXPECT_GE(r.native.electrical_acquired,wall);
}
TEST(M7CarlaClock, StartupDependencyWaitDoesNotSuppressOriginalEcuReleases) {
    WallRig rig({1,42,7},99,wall,model);WallReport r;
    for(unsigned i=1;i<=84;++i) {
        std::optional<WallReceipt> receipt;
        if(i==13 || i==23 || i==64) {
            const unsigned index=i==13?1:i==23?2:3;
            auto c=frame(index,wall+(i-1)*ms);
            c.applied=c.oldest=c.acquired_begin-ms;
            receipt=WallReceipt{{99,c.work.frame,c.acquired_begin,{0,0,0,0}},c.work,wall_domain,c};
        }
        r=rig.service(wall+i*ms+(i<50?60000:90000),receipt);
        ASSERT_FALSE(r.failed)<<i<<' '<<r.reason;
    }
    const auto startup=rig.startup_observations();
    for(unsigned i=0;i<5;++i) {
        EXPECT_EQ(startup[i].first_body_ns,startup[i].first_due_ns)<<i;
        EXPECT_EQ(startup[i].first_body_fault,0)<<i;
        EXPECT_EQ(startup[i].first_wait_mask,6U)<<i;
        EXPECT_LT(startup[i].first_due_power_dependency_ns,startup[i].enable_ns);
    }
    for(const auto& actual:r.native.native_export->actual)EXPECT_TRUE(actual);
    EXPECT_FALSE(r.native.armed); // no fabricated ready input or permission
}
TEST(M7CarlaClock, HostStopPhasesShiftOnlyThePowerBodyGrid) {
    WallRig rig({1,42,7},99,wall,model,5*ms,50*ms,30);
    rig.enable_continuous_stop(WallStopReleasePhases{8*ms,0,3*ms,true});
    for(unsigned tick=1;tick<=65;++tick) {
        std::optional<WallReceipt> receipt;
        if(tick>=13 && tick%5==3) {
            const unsigned index=(tick-13)/5+1;
            auto c=frame(index,wall+(tick-1)*ms);
            auto& w=c.work;
            w.begin=model+(index-1)*5*ms;w.end=w.begin+5*ms;w.oldest=w.begin;
            w.dt=double(.005f*(1.f/320.f));w.wheel={0,{7,99+index,w.begin},w.begin};
            c.applied=c.oldest=c.acquired_begin-ms;
            receipt=WallReceipt{{99,w.frame,c.acquired_begin,{0,0,0,0}},w,wall_domain,c};
        }
        const auto r=rig.service(wall+tick*ms+60000,receipt);
        ASSERT_FALSE(r.failed)<<tick<<' '<<r.reason;
    }
    const auto startup=rig.startup_observations();
    for(unsigned leaf=0;leaf<4;++leaf) {
        const auto& row=startup[leaf];
        const auto period=(leaf==3?20:10)*ms;
        ASSERT_GE(row.first_body_ns,row.enable_ns+period);
        EXPECT_LT(row.first_body_ns,row.enable_ns+period+ms);
    }
    const auto& power=startup[4];
    ASSERT_GE(power.first_body_ns,power.enable_ns+10*ms);
    EXPECT_GE(power.first_body_ns%(10*ms),ms);
    EXPECT_LT(power.first_body_ns%(10*ms),2*ms);
    EXPECT_EQ(power.first_due_ns,power.first_body_ns);
}
TEST(M7CarlaClock, StartupMissingEnergyRetainsOriginalThirtyMsProtection) {
    WallRig rig({1,42,7},99,wall,model);WallReport r;Time first=0;
    for(unsigned i=1;i<=66;++i) {
        std::optional<WallReceipt> receipt;
        if(i==13 || i==23) {
            auto c=frame(i==13?1:2,wall+(i-1)*ms);
            c.applied=c.oldest=c.acquired_begin-ms;
            receipt=WallReceipt{{99,c.work.frame,c.acquired_begin,{0,0,0,0}},c.work,wall_domain,c};
        }
        r=rig.service(wall+i*ms+60000,receipt);
        if(r.failed && !first)first=r.protected_at;
    }
    const auto enable=rig.startup_observations()[0].enable_ns;
    EXPECT_GT(first,enable+30*ms);EXPECT_LE(first,enable+31*ms);
    EXPECT_FALSE(r.native.armed);EXPECT_EQ(r.native.credit_mask,0U);
    for(const auto& row:rig.startup_observations())EXPECT_EQ(row.first_body_ns,row.first_due_ns);
}
TEST(M7CarlaClock, SensorIngressHandlesDriftingPhysicsPhaseWithoutExtraControlJobs) {
    WallRig rig({1,42,7},99,wall,model);
    std::array<Report,3> history{};WallReport r;unsigned frames=0;
    for(unsigned i=1;i<=1500;++i) {
        std::optional<WallReceipt> receipt;
        if(i>11 && i%11==1) {
            auto c=frame(++frames,wall+(i-1)*ms);
            c.applied=wall+(i-2)*ms;
            const auto& applied=history[(i-2)%3];
            c.coils=applied.coils;c.coil_source=applied.coil_source;c.oldest=c.applied;
            for(auto source:applied.actual_sources)if(source)c.oldest=std::min(c.oldest,source);
            if(applied.sensor_wheel)c.oldest=std::min(c.oldest,applied.sensor_wheel->source);
            receipt=WallReceipt{{99,c.work.frame,c.acquired_begin,{0,0,0,0}},c.work,wall_domain,c};
        }
        r=rig.service(wall+i*ms,receipt);history[i%3]=r.native;
        ASSERT_FALSE(r.failed)<<i<<' '<<r.reason;
    }
    EXPECT_TRUE(r.native.armed);EXPECT_LE(r.native.controller_releases,75U);
    EXPECT_EQ(r.native.electrical->end,model+frames*10*ms);
}
TEST(M7CarlaClock, FiveMsWorkRequiresMatchingExplicitCarlaProfile) {
    auto c=frame(1,wall+6*ms);c.work.end=c.work.begin+5*ms;
    c.work.dt=double(.005f*(1.f/320.f));c.applied=wall+5*ms;c.oldest=c.applied;
    EXPECT_FALSE(c.work.valid());EXPECT_TRUE(c.work.valid(5*ms));
    for(const auto step:{5*ms,10*ms}) {
        m7_external::ActuatorElectrical m(wall,42,m7_external::PlantExecution::CarlaObservedWork,model,step);
        std::array<std::optional<simulation::OwnerActuation>,5> outputs{};
        for(unsigned i=1;i<=7;++i)ASSERT_TRUE(m.advance_actuators(wall+i*ms,{},outputs,0));
        EXPECT_EQ(m.settle_carla_frame(c),step==5*ms);
        if(step==5*ms) {
            EXPECT_EQ(m.electrical_time(),model+5*ms);EXPECT_EQ(m.electrical_acquisition(),wall+6*ms);
            EXPECT_FALSE(m.settle_carla_frame(c));
        }
    }
    EXPECT_THROW(m7_external::ActuatorElectrical(wall,42,m7_external::PlantExecution::DeferredObservedWork,0,5*ms),std::invalid_argument);
}

}
