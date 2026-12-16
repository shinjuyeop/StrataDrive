#include "wall_rig.hpp"
#include "wall_bridge.hpp"
#include "ordered_feedback.hpp"
#include <gtest/gtest.h>
#include <atomic>
#include <thread>
using namespace stratadrive;
namespace {
using namespace m7_functional;
constexpr Time start=1000000000000ULL;
m7_native::Input input(const Report& r) {
    m7_native::Input in;const auto& e=*r.native_export;
    in.observed=e.observed;in.enable=e.enable;in.normal=e.normal;in.protection_since=e.protection_since;
    in.protection_selected_mask=e.protection_selected_mask;in.actual=e.actual;in.commands=e.commands;
    in.release=e.release;in.credit=e.credit;in.permission=e.permission;
    in.release_mask=r.release_mask;in.credit_mask=r.credit_mask;in.service_mask=r.service_mask;return in;
}
WallReceipt sample(unsigned i) {
    m7_external::SolverWork w;w.frame=100+i;w.begin=start+(i-1)*10*ms;w.end=w.begin+10*ms;
    w.oldest=w.begin;w.dt=double(.01f*(1.f/320.f));w.wheel={0,{7,99+i,w.begin},w.begin};
    return {{99,w.frame,w.end,{0,0,0,0}},w,wall_domain};
}
TEST(M7WallAdmission, PreferCompleteParentOnlyInsideLiveNormalHandover) {
    m7_native::Output out;
    out.normal=true;
    out.parent_sequences={15198,15198,15199};
    const auto wait=[&](Time elapsed,Time remaining) {
        return m7_native::wait_for_matching_parents(out,start,start+elapsed,start+remaining,300000);
    };
    EXPECT_TRUE(wait(124637,4952091));
    EXPECT_TRUE(wait(2499999,2800001));
    EXPECT_FALSE(wait(2500000,4952091));
    EXPECT_TRUE(wait(0,2800000));
    EXPECT_FALSE(wait(1200000,1500000));
    EXPECT_TRUE(wait(1200000,1500001));
    EXPECT_FALSE(wait(1200000,1199999));
    EXPECT_TRUE(m7_native::wait_for_matching_parents(out,start,start+100000,start+3549587,2000000));
    EXPECT_FALSE(m7_native::wait_for_matching_parents(out,start,start+1549587,start+3549587,2000000));
    EXPECT_FALSE(wait(0,0));
    out.parent_sequences[0]=15199;
    EXPECT_TRUE(wait(0,4952091));
    out.parent_sequences[1]=15199;
    EXPECT_FALSE(wait(0,4952091));
    out.parent_sequences[0]=15198;
    out.protection=true;
    EXPECT_FALSE(wait(0,4952091));
    out.protection=false;
    out.normal_stop=true;
    EXPECT_FALSE(wait(0,4952091));
    out.normal_stop=false;
    out.normal=false;
    EXPECT_FALSE(wait(0,4952091));
}
TEST(M7WallAdmission, RemoteStationarySlotPreservesBothPacketsAndRejectsInvalidLengths) {
    using namespace m7_native;
    SharedPacket request{}, result{}, slot{};
    request.size=2;request.bytes[0]=0x98;request.bytes[1]=0x17;
    result.size=1;result.bytes[0]=0xb2;
    ASSERT_TRUE(pack_remote_stop(request,result,slot));
    Input in;
    ASSERT_TRUE(restore(slot,in.commands[0]));
    ASSERT_TRUE(restore_remote_stop(in));
    EXPECT_EQ(shared_packet(in.stop_requests[0]).size,request.size);
    EXPECT_EQ(shared_packet(in.stop_results[0]).size,result.size);
    EXPECT_EQ(std::memcmp(in.stop_requests[0]->bytes.data(),request.bytes,request.size),0);
    EXPECT_EQ(in.stop_results[0]->bytes[0],result.bytes[0]);
    in.normal=true;
    EXPECT_FALSE(restore_remote_stop(in));
    in.normal=false;
    in.commands[0]->bytes[5]++;
    EXPECT_FALSE(restore_remote_stop(in));
    request.size=512;
    EXPECT_FALSE(pack_remote_stop(request,result,slot));
}
TEST(M7WallAdmission, RemoteReceiptBoundsDoNotExtendExpiryOrRefreshProof) {
    using namespace m7_native;
    const Time low=start+10*ms, high=low+3*ms;
    Input in;
    in.service_mask=255;
    Output out;
    auto eligible=[&](Time observed) {
        Admission gate(1,start,ClockPolicy::RemoteMonotonic);
        in.observed=observed;
        return gate.eligible(in,gate.received_clock(low,high,observed),out);
    };
    EXPECT_TRUE(eligible(low+2*ms));   // received before the physical decision
    EXPECT_TRUE(eligible(high-4*ms));  // worst-case 4ms including clock width
    EXPECT_FALSE(eligible(high-4*ms-1));
    EXPECT_FALSE(eligible(high+1));
    RemoteWallBridge bridge;
    bridge.lower=-2*ms;
    bridge.upper=ms;
    bridge.calibrated_at=start;
    EXPECT_TRUE(bridge.valid(start));
    EXPECT_FALSE(bridge.valid(start+1000000000));
    EXPECT_EQ(bridge.first_host(high+10*ms),high+10*ms-bridge.upper);
}
TEST(M7WallAdmission, NormalThenZeroTorqueProtectionWithoutInventingFreshWheel) {
    WallRig rig({1,42,7},99,start);m7_native::Admission gate(42,start,m7_native::ClockPolicy::HostMonotonic);
    unsigned normals=0,protected_frames=0;Time original_wheel=0;
    for(unsigned i=1;i<=1800;++i) {
        if(i==1501)rig.protect("test delivery outage");
        auto r=rig.service(start+i*ms,i<=1500 && i%10==0?std::optional<WallReceipt>(sample(i/10)):std::nullopt);
        if(i<=1500){ASSERT_FALSE(r.failed)<<r.reason;}
        const auto in=input(r.native);m7_native::Output out;
        if(!gate.eligible(in,start+i*ms,out))continue;
        ASSERT_TRUE(gate.accept(in,start+i*ms,out))<<gate.error();
        normals+=out.normal;protected_frames+=out.protection;
        if(i==1500)original_wheel=r.native.sensor_wheel->source;
        if(i>1600 && out.protection){EXPECT_EQ(out.torque,0);EXPECT_EQ(r.native.sensor_wheel->source,start+1500*ms);}
    }
    EXPECT_GT(normals,100U);EXPECT_GT(protected_frames,50U);EXPECT_NE(original_wheel,0U);
}
TEST(M7WallAdmission, FunctionalGateCannotAcceptMonotonicInit) {
    WallRig rig({1,42,7},99,start);m7_native::Admission gate(42,start);
    for(unsigned i=1;i<=100;++i) {
        const auto r=rig.service(start+i*ms,i%10==0?std::optional<WallReceipt>(sample(i/10)):std::nullopt);
        if(i==100){m7_native::Output out;EXPECT_FALSE(gate.accept(input(r.native),start+i*ms,out));}
    }
}
TEST(M7WallAdmission, InitFaultCannotInventMissingProtectiveActual) {
    WallRig rig({1,42,7},99,start);m7_native::Admission gate(42,start,m7_native::ClockPolicy::HostMonotonic);
    unsigned accepted_init=0,protected_frames=0;std::string why;
    for(unsigned i=1;i<=400;++i) {
        if(i==101)rig.protect("startup sensor outage");
        auto r=rig.service(start+i*ms,i<=100 && i%10==0?std::optional<WallReceipt>(sample(i/10)):std::nullopt);
        auto in=input(r.native);m7_native::Output out;
        if(!gate.eligible(in,start+i*ms,out,&why))continue;
        ASSERT_TRUE(gate.accept(in,start+i*ms,out))<<gate.error();
        EXPECT_FALSE(out.normal);
        accepted_init+=!out.empty;
        protected_frames+=out.protection;
    }
    EXPECT_GT(accepted_init,0U);EXPECT_EQ(protected_frames,0U);
    EXPECT_EQ(why,"native_protection_authority");
}
TEST(M7SharedChannel, ConcurrentCopiesCannotTearAndCachedReadKeepsOriginalIdentity) {
    struct Value {std::uint64_t sequence;std::uint64_t elements[320];};
    m7_native::SharedLatest<Value> channel;
    m7_native::SharedWriter<Value> writer;m7_native::SharedReader<Value> reader;
    std::atomic<bool> done{false};
    std::thread thread([&]{for(std::uint64_t i=1;i<=50000;++i){Value v{};v.sequence=i;for(auto& x:v.elements)x=i;writer.publish(channel,v);}done.store(true);});
    std::uint64_t previous=0;unsigned reads=0;
    do {Value v{};if(reader.read(channel,v)){EXPECT_GE(v.sequence,previous);for(auto x:v.elements)EXPECT_EQ(x,v.sequence);previous=v.sequence;++reads;}}while(!done.load());
    thread.join();Value a{},b{};ASSERT_TRUE(reader.read(channel,a));ASSERT_TRUE(reader.read(channel,b));
    EXPECT_EQ(a.sequence,50000U);EXPECT_EQ(b.sequence,a.sequence);EXPECT_GT(reads,0U);
}
TEST(M7SharedChannel, BoundIdentityRejectsOtherRunSessionGenerationAndOldAbi) {
    m7_native::WallBridge b;const std::string run="01234567-89ab-cdef-0123-456789abcdef";
    b.signal={m7_native::wall_signal_magic,start,42,0};b.actor=99;b.model_initial=1000000000;
    b.session=3;b.generation=5;std::memcpy(b.run,run.c_str(),37);
    const auto valid=[&]{return m7_native::bridge_identity(b,42,start,99,1000000000,3,5,run);};
    ASSERT_TRUE(valid());
    ++b.session;EXPECT_FALSE(valid());--b.session;
    ++b.generation;EXPECT_FALSE(valid());--b.generation;
    b.run[0]='f';EXPECT_FALSE(valid());b.run[0]='0';
    b.abi=1;EXPECT_FALSE(valid());b.abi=2;EXPECT_FALSE(valid());b.abi=3;
    b.model_step=5000000;EXPECT_FALSE(valid());
    EXPECT_TRUE(m7_native::bridge_identity(b,42,start,99,1000000000,3,5,run,5000000));
    b.model_step=10000000;
    ++b.actor;EXPECT_FALSE(valid());--b.actor;
    ++b.model_initial;EXPECT_FALSE(valid());--b.model_initial;
    EXPECT_TRUE(valid());m7_native::wall_trip(&b.signal);EXPECT_FALSE(valid());
}
// The old standalone owner tests supplied a new receipt even when admission
// would have refused physics. Here a receipt exists ONLY after an accepted
// step. This exposes the feedback/admission circular wait without an engine.
TEST(M7WallAdmission, CoupledFiveMsPlantProgressWithoutRelaxingNativeBudgets) {
    for(const Time step:{10*ms,5*ms}) {
        constexpr Time model=1000000000;
        WallRig rig({1,42,7},99,start,model,step);
        m7_native::Admission gate(42,start,m7_native::ClockPolicy::HostMonotonic,step);
        std::optional<WallReceipt> pending;
        Time due=start+step;unsigned frames=0,normal=0;WallReport r;
        for(unsigned i=1;i<=4000;++i) {
            const auto now=start+i*ms+50000+(i*7919U)%20000;
            r=rig.service(now,pending);pending.reset();
            if(r.failed)break;
            if(now<due)continue;
            const auto in=input(r.native);m7_native::Output out;
            if(!gate.eligible(in,now,out,nullptr,4*ms))continue;
            ASSERT_TRUE(gate.accept(in,now,out))<<gate.error();
            ++frames;normal+=out.normal;
            if(!out.empty){EXPECT_LE(now+step-out.oldest_actuator,30*ms);}
            // 5ms is an absolute plant release grid; the native owner above
            // still runs exactly once at NOW, never replays ECU invocations.
            due=step==5*ms?start+(frames+1)*step:now+step;
            m7_external::CarlaWork c;auto& w=c.work;
            w.frame=100+frames;w.begin=model+(frames-1)*step;w.end=w.begin+step;w.oldest=w.begin;
            w.dt=double((step==5*ms?.005f:.01f)*(1.f/320.f));
            w.wheel={0,{7,99+frames,w.begin},w.begin};w.torque=out.torque;
            c.applied=now;c.acquired_begin=now+500000;c.acquired_end=c.acquired_begin+1000;
            c.oldest=out.oldest_actuator?out.oldest_actuator:now;c.coils=r.native.coils;c.coil_source=r.native.coil_source;
            pending=WallReceipt{{99,w.frame,c.acquired_begin,{0,0,0,0}},w,wall_domain,c};
        }
        if(step==5*ms) {
            EXPECT_FALSE(r.failed)<<r.reason;EXPECT_EQ(frames,800U);EXPECT_GT(normal,600U);
            EXPECT_LE(r.native.controller_releases,200U);
        } else {EXPECT_TRUE(r.failed);EXPECT_EQ(normal,0U);}
    }
}
TEST(M7WallAdmission, FiveMsIsNotAnImplicitFunctionalClockChange) {
    m7_native::Admission gate(42,start,m7_native::ClockPolicy::Functional,5*ms);
    m7_native::Input in;in.observed=start;in.service_mask=255;m7_native::Output out;
    EXPECT_FALSE(gate.accept(in,start,out));
    EXPECT_THROW(WallRig(Scope{1,42,7},99,start,0,5*ms),std::runtime_error);
}
TEST(M7WallAdmission, ReceptionContinuesAcrossPlantGapWithoutGrantingTicks) {
    WallRig rig({1,42,7},99,start);m7_native::Admission gate(42,start,m7_native::ClockPolicy::HostMonotonic,5*ms);
    unsigned normal=0,protected_frames=0,ingress=0;Time old_source=0;
    for(unsigned i=1;i<=1800;++i) {
        if(i==1501)rig.protect("test physics withholding");
        const auto r=rig.service(start+i*ms,i<=1500 && i%10==0?std::optional<WallReceipt>(sample(i/10)):std::nullopt);
        const auto in=input(r.native);m7_native::Output out;
        if(gate.started()){ASSERT_TRUE(gate.ingest(in,start+i*ms))<<gate.error();++ingress;}
        if(i==1500)old_source=r.native.sensor_wheel->source;
        if(i>1500 && i<=1600)continue; // receive, but deliberately no physics admission
        if(!gate.eligible(in,start+i*ms,out,nullptr,4*ms))continue;
        ASSERT_TRUE(gate.accept(in,start+i*ms,out))<<gate.error();
        normal+=out.normal;protected_frames+=out.protection;
        if(i>1600 && out.protection) {
            EXPECT_EQ(out.torque,0);EXPECT_EQ(r.native.sensor_wheel->source,old_source);
        }
    }
    EXPECT_GT(normal,100U);EXPECT_GT(protected_frames,100U);EXPECT_GT(ingress,1500U);
}
TEST(M7WallAdmission, PreviewUsesClockAfterIngressWithoutChangingSourceTime) {
    WallRig rig({1,42,7},99,start);
    m7_native::Admission gate(42,start,m7_native::ClockPolicy::HostMonotonic,5*ms);
    unsigned backwards_rejected=0,normal=0;
    for(unsigned i=1;i<=1500;++i) {
        const Time before=start+i*ms,received=before+1000,after=received+1000;
        const auto r=rig.service(before,i%10==0?std::optional<WallReceipt>(sample(i/10)):std::nullopt);
        ASSERT_FALSE(r.failed)<<r.reason;
        const auto in=input(r.native);m7_native::Output out;
        const bool started=gate.started();
        if(started){ASSERT_TRUE(gate.ingest(in,received))<<gate.error();}
        if(!gate.eligible(in,after,out,nullptr,4*ms))continue;
        if(started && out.normal) {
            m7_native::Output stale;std::string why;
            EXPECT_FALSE(gate.eligible(in,before,stale,&why,4*ms));
            EXPECT_TRUE(why=="native_current_actual_missing" || why=="native_permission_unavailable")<<why;
            ++backwards_rejected;
            // The rejected preview must not poison the canonical receiver.
            EXPECT_TRUE(gate.error().empty());
        }
        ASSERT_TRUE(gate.accept(in,after,out))<<gate.error();
        if(out.normal) {
            ++normal;
            for(const auto source:out.sources)EXPECT_LE(source,before);
            EXPECT_LE(after+5*ms-out.oldest_actuator,30*ms);
        }
    }
    EXPECT_GT(backwards_rejected,100U);EXPECT_GT(normal,100U);
}
TEST(M7WallAdmission, StructuredPreviewKeepsOriginalIntervalAndExpiry) {
    EXPECT_EQ(m7_native::wall_preview_reserve(false),4*ms);
    EXPECT_EQ(m7_native::wall_preview_reserve(true),2*ms);
    WallRig rig({1,42,7},99,start);
    m7_native::Admission gate(42,start,m7_native::ClockPolicy::HostMonotonic,5*ms);
    unsigned saved_waits=0;
    for(unsigned i=1;i<=1500;++i) {
        const Time now=start+i*ms;
        const auto r=rig.service(now,i%10==0?std::optional<WallReceipt>(sample(i/10)):std::nullopt);
        ASSERT_FALSE(r.failed)<<r.reason;
        const auto in=input(r.native);m7_native::Output out,old;
        if(gate.started()){ASSERT_TRUE(gate.ingest(in,now))<<gate.error();}
        if(!gate.eligible(in,now,out,nullptr,m7_native::wall_preview_reserve(true)))continue;
        if(out.normal) {
            if(!gate.eligible(in,now,old,nullptr,m7_native::wall_preview_reserve(false)))++saved_waits;
            EXPECT_GT(out.exclusive_expiry,now+7*ms);
            EXPECT_LE(now+7*ms-out.oldest_actuator,30*ms);
            const auto expiry=out.exclusive_expiry;
            // The same proof cannot be extended through its original expiry.
            EXPECT_FALSE(gate.eligible(in,expiry-5*ms,old,nullptr,0));
            m7_native::Output final;
            ASSERT_TRUE(gate.accept(in,now,final))<<gate.error();
            EXPECT_EQ(final.exclusive_expiry,expiry);
            EXPECT_EQ(final.oldest_actuator,out.oldest_actuator);
        } else {ASSERT_TRUE(gate.accept(in,now,out))<<gate.error();}
    }
    EXPECT_GT(saved_waits,50U);
}
TEST(M7WallAdmission, PurgeSlicePreviewKeepsOriginalFinalGate) {
    EXPECT_EQ(m7_native::wall_preview_reserve(false,true),4*ms);
    EXPECT_EQ(m7_native::wall_preview_reserve(true,true),ms);
    WallRig rig({1,42,7},99,start);
    m7_native::Admission gate(42,start,m7_native::ClockPolicy::HostMonotonic,5*ms);
    unsigned normal=0;
    for(unsigned i=1;i<=1500;++i) {
        const Time now=start+i*ms;
        const auto r=rig.service(now,i%10==0?std::optional<WallReceipt>(sample(i/10)):std::nullopt);
        ASSERT_FALSE(r.failed)<<r.reason;
        const auto in=input(r.native);m7_native::Output out,final;
        if(gate.started()){ASSERT_TRUE(gate.ingest(in,now))<<gate.error();}
        if(!gate.eligible(in,now,out,nullptr,m7_native::wall_preview_reserve(true,true)))continue;
        if(out.normal) {
            ++normal;EXPECT_GT(out.exclusive_expiry,now+6*ms);
            EXPECT_LE(now+6*ms-out.oldest_actuator,30*ms);
            EXPECT_FALSE(gate.eligible(in,out.exclusive_expiry-5*ms,final,nullptr,0));
        }
        ASSERT_TRUE(gate.accept(in,now,final))<<gate.error();
        EXPECT_EQ(final.exclusive_expiry,out.exclusive_expiry);
        EXPECT_EQ(final.oldest_actuator,out.oldest_actuator);
    }
    EXPECT_GT(normal,100U);
}
TEST(M7WallAdmission, RecoveryPreviewKeepsOriginalGateAfterStaging) {
    EXPECT_EQ(m7_native::wall_preview_reserve(false,true,true),4*ms);
    EXPECT_EQ(m7_native::wall_preview_reserve(true,false,true),2*ms);
    EXPECT_EQ(m7_native::wall_preview_reserve(true,true,true),300000U);
    WallRig rig({1,42,7},99,start);
    m7_native::Admission gate(42,start,m7_native::ClockPolicy::HostMonotonic,5*ms);
    unsigned normal=0,saved_waits=0;
    for(unsigned i=1;i<=7500;++i) {
        const Time now=start+i*200000;
        const auto r=rig.service(now,i%50==0?std::optional<WallReceipt>(sample(i/50)):std::nullopt);
        ASSERT_FALSE(r.failed)<<r.reason;
        const auto in=input(r.native);m7_native::Output out,old,final;
        if(gate.started()){ASSERT_TRUE(gate.ingest(in,now))<<gate.error();}
        if(!gate.eligible(in,now,out,nullptr,m7_native::wall_preview_reserve(true,true,true)))continue;
        if(out.normal) {
            ++normal;
            if(!gate.eligible(in,now,old,nullptr,ms))++saved_waits;
            EXPECT_GT(out.exclusive_expiry,now+5*ms+300000);
            EXPECT_LE(now+5*ms+300000-out.oldest_actuator,30*ms);
            EXPECT_FALSE(gate.eligible(in,out.exclusive_expiry-5*ms,old,nullptr,0));
        }
        // Real staging consumes time; acceptance still needs the original
        // entire 5ms interval at this later clock, with unmodified expiry.
        ASSERT_TRUE(gate.accept(in,now+150000,final))<<gate.error();
        EXPECT_EQ(final.exclusive_expiry,out.exclusive_expiry);
        EXPECT_EQ(final.oldest_actuator,out.oldest_actuator);
    }
    EXPECT_GT(normal,100U);EXPECT_GT(saved_waits,0U);
}
TEST(M7WallAdmission, TenMsPreviewAndFinalIntervalRespectOriginalExclusiveExpiry) {
    WallRig rig({1,42,7},99,start);
    constexpr Time interval=10*ms;
    m7_native::Admission gate(42,start,m7_native::ClockPolicy::HostMonotonic,interval);
    const Time reserve[]={m7_native::wall_preview_reserve(true),m7_native::wall_preview_reserve(true,true,true)};
    const Time wider[]={m7_native::wall_preview_reserve(false),m7_native::wall_preview_reserve(true,true)};
    unsigned checked[2]={};
    for(unsigned i=1;i<=7500;++i) {
        const Time now=start+i*200000;
        const auto r=rig.service(now,i%50==0?std::optional<WallReceipt>(sample(i/50)):std::nullopt);
        ASSERT_FALSE(r.failed)<<r.reason;
        const auto in=input(r.native);
        m7_native::Output initial,actual;
        if(gate.started()){ASSERT_TRUE(gate.ingest(in,now))<<gate.error();}
        if(!gate.eligible(in,now,initial))continue;
        if(initial.normal) {
            const auto expiry=initial.exclusive_expiry;
            ASSERT_GT(expiry,now+interval);
            // Only inspect copies at the boundary. An independent proof may
            // expire sooner, so never extend it to reach the interval limit.
            for(unsigned k=0;k<2;++k) {
                if(expiry<=now+interval+reserve[k])continue;
                const auto preview=expiry-interval-reserve[k]-1;
                m7_native::Output staged,other,final;
                if(!gate.eligible(in,preview,staged,nullptr,reserve[k]))continue;
                EXPECT_EQ(staged.exclusive_expiry,expiry);
                EXPECT_EQ(staged.sources,initial.sources);
                EXPECT_EQ(staged.oldest_actuator,initial.oldest_actuator);
                EXPECT_FALSE(gate.eligible(in,preview,other,nullptr,wider[k]));
                EXPECT_FALSE(gate.eligible(in,preview+1,other,nullptr,reserve[k]));
                if(!gate.eligible(in,expiry-interval-1,final))continue;
                EXPECT_EQ(final.exclusive_expiry,expiry);
                EXPECT_EQ(final.sources,initial.sources);
                EXPECT_EQ(final.oldest_actuator,initial.oldest_actuator);
                EXPECT_FALSE(gate.eligible(in,expiry-interval,other));
                ++checked[k];
            }
        }
        // Advance the canonical receiver only with the original observation.
        ASSERT_TRUE(gate.accept(in,now,actual))<<gate.error();
        EXPECT_EQ(actual.exclusive_expiry,initial.exclusive_expiry);
        EXPECT_EQ(actual.oldest_actuator,initial.oldest_actuator);
    }
    EXPECT_GT(checked[0],0U);EXPECT_GT(checked[1],0U);
}
}


namespace {
using namespace stratadrive::m7_native;

TEST(OrderedHandover, DuePumpConsumesCompletedBatchExactlyOnceBeforeSelection) {
    auto bridge = std::make_unique<OrderedWallBridge>();
    Admission gate(42, 100, ClockPolicy::RemoteMonotonic);
    OrderedFeedback receiver(*bridge, gate, []() -> Time { return 500; });
    std::lock_guard<std::mutex> lock(receiver.gate_mutex);
    OrderedProofQueue::Item batch[2]{};
    batch[0].sequence = 10;
    batch[0].proof.observed = 200;
    batch[0].proof.actual[1].size = 1;
    batch[0].proof.actual[1].bytes[0] = 7;
    ASSERT_TRUE(bridge->fifo.publish(batch, 1, batch[0].proof));
    ASSERT_EQ(receiver.drain_locked(), 1U);
    batch[0].sequence = 11;
    batch[0].proof.observed = 201;
    batch[1] = batch[0];
    batch[1].sequence = 12;
    batch[1].proof.observed = 202;
    batch[1].proof.actual[1].bytes[0] = 8;
    auto complete = batch[1].proof;
    complete.energy_end = 9000;
    ASSERT_TRUE(bridge->fifo.publish(batch, 2, complete));
    SharedProof selected{};
    ASSERT_TRUE(receiver.selected(selected));
    EXPECT_EQ(selected.actual[1].bytes[0], 7);
    EXPECT_EQ(receiver.drain_locked(), 2U);
    ASSERT_TRUE(receiver.selected(selected));
    EXPECT_TRUE(equal_feedback(selected, complete));
    EXPECT_EQ(selected.observed, 202U);
    EXPECT_EQ(selected.energy_end, 9000U);
    EXPECT_EQ(receiver.drain_locked(), 0U);
    EXPECT_FALSE(gate.started());
}

TEST(OrderedHandover, InvalidIntermediateSequenceTripsEvenWithValidTail) {
    auto bridge = std::make_unique<OrderedWallBridge>();
    Admission gate(42, 100, ClockPolicy::RemoteMonotonic);
    OrderedFeedback receiver(*bridge, gate, []() -> Time { return 500; });
    std::lock_guard<std::mutex> lock(receiver.gate_mutex);
    OrderedProofQueue::Item batch[3]{};
    for (unsigned i = 0; i < 3; ++i) {
        batch[i].sequence = 10 + i;
        batch[i].proof.observed = 200 + i;
    }
    batch[1].sequence = batch[0].sequence;
    ASSERT_TRUE(bridge->fifo.publish(batch, 3, batch[2].proof));
    EXPECT_EQ(receiver.drain_locked(), 3U);
    EXPECT_STREQ(receiver.failure, "ordered_feedback_sequence");
    EXPECT_TRUE(bridge->original.route.original.local.original.server_trip);
    SharedProof selected{};
    EXPECT_FALSE(receiver.selected(selected));
    EXPECT_FALSE(gate.started());
}
}
