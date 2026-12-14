#pragma once
// M7 opt-in functional admission. Trusted local launch binds the native owner;
// CRC/ACK packets do not authenticate arbitrary clients. No M6 wire changes.
#include "owner_wire.hpp"
#include "steering_receiver.hpp"
#include "brake_receiver.hpp"
#include "drive_receiver.hpp"
#include "bms_receiver.hpp"
#include <algorithm>
#include <memory>
#include <string>

namespace stratadrive::m7_native {
using Time=std::uint64_t;
constexpr Time domain=0x4d3746554e435449ULL,step=10000000,age=30000000;
constexpr Time init_offset=8000000; // explicit M7-only INIT phase, all native periods unchanged
// Extra staging slack for the read-only host preview. The final gate still
// checks the full original physics interval, timestamps and 30ms age limits.
// The opt-in structured path removes the JSON round trip; retain 2ms slack.
constexpr Time wall_preview_reserve(bool structured,bool purge_slice=false,bool recovery_preview=false) {
  return structured?(purge_slice?(recovery_preview?300000:1000000):2000000):4000000;
}
using Packet=std::optional<remote::OwnerPacket>;
struct Input {
    Time observed=0,enable=0;
    bool normal=false;
    Time protection_since=0;
    unsigned protection_selected_mask=0;
    unsigned service_mask=0,credit_mask=0,release_mask=0;
    std::array<Packet,3> actual,commands,stop_requests,stop_results;
    std::array<Packet,8> release;
    std::array<Packet,7> credit;
    Packet permission;
};
struct Output {
    bool empty=true,normal=false,protection=false,normal_stop=false;
    double angle=0,torque=0,pressure=0;
    std::array<Time,3> sources{};
    std::array<std::uint32_t,3> parent_sequences{};
    Time oldest_actuator=0,oldest_dependency=0,exclusive_expiry=0;
};
// A preference between eligible normal proofs, never an admission rule.
// Keep room for staging under the prior authority. Every subsequent pump
// must ingest the latest proof and recheck eligibility, even at the cutoff.
inline bool wait_for_matching_parents(const Output& out,Time due,Time now,Time cutoff,Time reserve) {
    constexpr Time window=2500000;
    const auto& ids=out.parent_sequences;
    return out.normal && !out.protection && !out.normal_stop &&
        (ids[0]!=ids[1] || ids[1]!=ids[2]) &&
        now>=due && now-due<window && cutoff>now && cutoff-now>reserve;
}
inline bool same(const Packet& a,const Packet& b) {
    return a && b && a->size==b->size && std::equal(a->bytes.begin(),a->bytes.begin()+a->size,b->bytes.begin());
}
// Scheduling hint only. A grant in flight may precede the first three
// NormalPath Actuals. All authority is still checked at admission and apply.
inline bool normal_grant_in_flight(const Packet& packet) {
    if(!packet)return false;
    const auto message=remote::decode_owner_message(packet->bytes.data(),packet->size);
    const auto* request=message?std::get_if<transport::LeafRequest>(&message->payload):nullptr;
    const auto* frame=request?std::get_if<can::BmsFrame>(&request->frame):nullptr;
    const auto decoded=frame?can::decode_bms_frame(*frame):std::nullopt;
    const auto* grant=decoded?std::get_if<can::BmsDriveGrant>(&decoded->content):nullptr;
    return grant && grant->permission==can::BmsDrivePermission::AllowNormal;
}
// FunctionalSampledActual is an explicit simulation-only 10ms sample/hold
// profile. Original normal command authority must be valid at the acquisition
// barrier. Physical Actual/wheel/permission/credit still cover the whole step.
// A command may expire during that held interval; its ORIGINAL expiry remains
// in Output and the native owners must detect it before the next barrier.
// This profile supplies no command authority past expiry and no sub-10ms
// physical-response claim. The default prospective-authority gate is unchanged.
enum class ClockPolicy { Functional, HostMonotonic, FunctionalSampledActual, HostMonotonicStop, RemoteMonotonic };
class Admission {
public:
    Admission(std::uint32_t application,Time initial,ClockPolicy clock=ClockPolicy::Functional,Time interval=step,Time uncertainty=0)
        :application_(application),initial_(initial),grid_origin_(initial),requested_(initial+init_offset),clock_(clock),interval_(interval),uncertainty_(uncertainty) {}
    // A received NX proof was assembled before this Host observation. Intersect
    // that causal lower bound with the independent clock exchange. The latest
    // possible NX time (and thus every prospective expiry) stays unchanged.
    Time received_clock(Time earliest,Time latest,Time observed,Time future_growth=0) {
        if(clock_!=ClockPolicy::RemoteMonotonic)return earliest;
        const Time lower=observed<=latest?std::max(earliest,observed):earliest;
        uncertainty_=latest-lower;
        future_growth_=future_growth;
        return lower;
    }
    // Explicit local higher-epoch handover, never a reset of a failed gate.
    // Only the last accepted protected/stationary barrier can be retired.
    bool reinitialize(std::uint32_t application,Time barrier) {
        if(wall() || !error_.empty() || !protection_since_ || application<=application_ || barrier!=last_ || barrier>UINT64_MAX-init_offset-200000)return false;
        const auto drive=drive_->current_sample(barrier);const auto brake=brake_->current_sample(barrier);
        if(!drive || !brake || !drive->torque_nm || !drive->wheel_speed || !brake->pressure_pa ||
           std::abs(*drive->torque_nm)>.1 || std::abs(drive->wheel_speed->value_rad_s)>.01 || *brake->pressure_pa<100000 ||
           drive->wheel_speed->source_time_ns>barrier || barrier-drive->wheel_speed->source_time_ns>age)return false;
        Admission next(application,barrier,clock_,interval_);next.last_=barrier;next.grid_origin_=grid_origin_;
        // Preserve the original 0.2ms native job grid. Rounded CARLA elapsed
        // timestamps may differ by a few ns; no deadline/age is extended.
        next.requested_=grid_origin_+((barrier+init_offset-grid_origin_+199999)/200000)*200000;
        *this=std::move(next);return true;
    }
    // Read-only scheduling eligibility. All receiver cursors and latches in the
    // real admission are untouched; the server still checks the final proof.
    bool eligible(const Input& in,Time now,Output& output,std::string* why=nullptr,Time reserve=0) const {
        Admission copy(application_,initial_,clock_,interval_,uncertainty_);copy.reserve_=reserve;copy.future_growth_=future_growth_;
        copy.grid_origin_=grid_origin_;copy.requested_=requested_;copy.last_=last_;copy.enable_=enable_;copy.protection_since_=protection_since_;copy.normal_observed_=normal_observed_;
        copy.stop_=stop_;copy.holding_=holding_;copy.stop_causal_=stop_causal_;copy.stop_observed_=stop_observed_;
        copy.started_=started_;copy.normal_=normal_;copy.error_=error_;copy.cached_=cached_;
        copy.release_=release_;copy.permission_packet_=permission_packet_;copy.credit_=credit_;
        copy.steering_.reset(new can::SteeringReceiver(*steering_));copy.brake_.reset(new can::BrakeReceiver(*brake_));
        copy.drive_.reset(new can::DriveReceiver(*drive_));copy.permission_.reset(new can::BmsReceiver(*permission_));
        const bool ok=copy.accept(in,now,output);if(why)*why=copy.error();return ok;
    }
    bool accept(const Input& in,Time now,Output& output) {
        if(!error_.empty())return false;
        if((interval_!=step && (!wall() || interval_!=5000000)) || !application_ || !initial_ || reserve_>4000000 || uncertainty_>4000000 || future_growth_>4000000 || now>UINT64_MAX-interval_-reserve_-uncertainty_-future_growth_ || (wall()? (in.observed>now || now-in.observed+uncertainty_>4000000):in.observed!=now) ||
           now<initial_ || (last_ && (now<=last_ || (!wall() && (now-last_<step-999 || now-last_>step+999)))) ||
           in.service_mask!=255)return fail("native_clock_or_service");
        last_=now;
        const Time end=now+interval_+reserve_+uncertainty_+future_growth_;
        const bool empty=std::all_of(in.actual.begin(),in.actual.end(),[](const Packet& p){return !p;});
        if(empty) {
            if(started_ || normal_ || in.normal || in.protection_since || in.protection_selected_mask || now-initial_>=80000000)return fail("bootstrap_missing_actual");
            output={};return true; // bounded INIT tick with NO actuation, not a synthetic Actual
        }
        const bool protecting=in.protection_since!=0;
        const bool holding=!protecting && !in.normal && std::any_of(in.stop_requests.begin(),in.stop_requests.end(),[](const Packet& p){return bool(p);});
        if(holding && (clock_==ClockPolicy::HostMonotonic || protecting || !normal_))return fail("normal_stop_scope");
        // Original local protection can supersede a stop lease. It cannot reopen it.
        if(holding_ && !holding && !protecting)return fail("normal_stop_terminal");
        if(protecting) {
            if(!normal_ || in.normal || in.credit_mask!=0 || in.release_mask!=255 || now>UINT64_MAX-age-1 ||
               in.protection_selected_mask!=255 || in.protection_since<enable_ || in.protection_since>now ||
               (!protection_since_ && in.protection_since<=std::max(normal_observed_,stop_observed_)) ||
               (protection_since_ && in.protection_since!=protection_since_))return fail("native_protection_authority");
            for(unsigned i=0;i<8;++i)if(!same(in.release[i],release_[i]))return fail("native_protection_session");
            protection_since_=in.protection_since;
        } else {
            if(protection_since_ || in.protection_selected_mask)return fail("native_protection_terminal");
            if(!authority(in,now,end))return false;
        }
        if(!started_) {
            if(!in.enable || in.enable<initial_ || in.enable>now ||
               !steering_->start_session(application_,in.enable) || !brake_->start_session(application_,in.enable) ||
               !drive_->start_session(application_,in.enable) || !permission_->start_session(application_,in.enable))return fail("native_receiver_init");
            enable_=in.enable;stop_.reset(enable_);started_=true;
        }
        if(in.enable!=enable_)return fail("native_enable_changed");
        can::SteeringFrame sf;can::BrakeFrame bf;can::DriveFrame df;
        if(!actual(in.actual[0],0,sf) || !actual(in.actual[1],1,bf) || !actual(in.actual[2],2,df))return false;
        const auto accepted=can::ActuatorReceiveDecision::Accepted;
        if((!same(in.actual[0],cached_[0]) && steering_->receive(sf,now).decision!=accepted) ||
           (!same(in.actual[1],cached_[1]) && brake_->receive(bf,now).decision!=accepted) ||
           (!same(in.actual[2],cached_[2]) && drive_->receive(df,now).decision!=accepted))return fail("native_actual_receiver");
        auto s=steering_->current_sample(now);auto b=brake_->current_sample(now);auto d=drive_->current_sample(now);
        if(!s || !b || !d)return fail("native_current_actual_missing");
        Output out;out.empty=false;out.normal=in.normal;out.protection=protecting;
        out.normal_stop=holding;
        out.angle=*s->angle_rad;out.pressure=*b->pressure_pa;out.torque=*d->torque_nm;
        out.sources={s->source_time_ns,b->source_time_ns,d->source_time_ns};
        const auto bounds=std::minmax_element(out.sources.begin(),out.sources.end());
        if(*bounds.second-*bounds.first>10000000)return fail("native_actual_skew");
        for(auto source:out.sources)if(!covers(source,now,end,age))return fail("native_actual_interval");
        out.oldest_actuator=*bounds.first;
        // Local protection is terminal authority, not an invented normal lease.
        // This is the exclusive freshness limit of the ORIGINAL Actual samples.
        out.exclusive_expiry=protecting?*bounds.first+age+1:credit_->expires_at_ns;
        // In the explicit wall terminal path, zero physical torque has no
        // wheel-speed dependency. This NEVER marks a stale wheel usable, never
        // permits nonzero/regen torque, and does not change DriveReceiver rules.
        const bool zero_protection=wall() && protecting && out.torque==0;
        if(!zero_protection) {
            if(!d->wheel_speed || !covers(d->wheel_speed->source_time_ns,now,end,age))return fail("native_wheel_interval");
            out.oldest_actuator=std::min(out.oldest_actuator,d->wheel_speed->source_time_ns);
        }
        out.oldest_dependency=out.oldest_actuator;
        if(protecting) {
            if(!protection_mode(*s) || !protection_mode(*b) || !protection_mode(*d) ||
               *bounds.first<protection_since_)return fail("native_protection_actual");
            if(wall() && out.torque!=0)return fail("wall_protection_requires_zero_torque");
            if(!zero_protection)out.exclusive_expiry=std::min(out.exclusive_expiry,d->wheel_speed->source_time_ns+age+1);
        } else if(holding) {
            const std::array<can::ActuatorMetadata,3> meta{can::ActuatorMetadata{s->sequence,s->epoch,s->source_time_ns,s->causal_sequence,s->local_state,s->origin},*b,*d};
            std::optional<ActuatorStopLease> lease;
            for(unsigned i=0;i<3;++i) {
                const auto zone=i<2?session::Role::FrontZone:session::Role::RearZone;
                const auto role=static_cast<session::Role>(i+2);
                const auto q=decode<transport::LeafRequest>(in.stop_requests[i],zone,role);
                const auto report=decode<transport::LeafReport>(in.stop_results[i],role,zone);
                const auto* a=report?std::get_if<transport::LeafResult>(&*report):nullptr;
                if(!q || !a)return false;
                if(q->epoch!=application_ || q->operation!=transport::LeafOperation::Stop || !q->lease ||
                   a->epoch!=q->epoch || a->token!=q->token || a->operation!=q->operation || !a->accepted ||
                   q->sent_ns<q->lease->source_time_ns || q->sent_ns>a->source_ns ||
                   a->source_ns>=q->deadline_ns || q->deadline_ns>q->lease->expires_at_ns ||
                   a->source_ns>meta[i].source_time_ns || q->lease->expires_at_ns<=end ||
                   !covers(q->lease->source_time_ns,now,end,50000000) ||
                   (lease && !same_stop_lease(*lease,*q->lease)))return fail("normal_stop_original_selection");
                if(meta[i].origin!=can::ActuatorOrigin::NormalPath || meta[i].local_state!=can::ActuatorLocalState::Init ||
                   meta[i].causal_sequence!=stop_causal_[i])return fail("normal_stop_actual_mode");
                lease=q->lease;
            }
            if(out.torque!=0 || d->wheel_speed->value_rad_s>kStopSpeedRadS ||
               out.pressure<kStopPressurePa || !stop_.accept(*lease,application_,now))return fail("normal_stop_stationary_lease");
            if(in.permission && !grant(in.permission,now,end,out,false))return false;
            out.exclusive_expiry=std::min({out.exclusive_expiry,lease->expires_at_ns,lease->source_time_ns+50000001});
            if(clock_==ClockPolicy::HostMonotonicStop) {
                out.exclusive_expiry=std::min(out.exclusive_expiry,out.oldest_actuator+age+1);
            }
            out.oldest_dependency=std::min(out.oldest_dependency,lease->source_time_ns);holding_=true;stop_observed_=now;
        } else if(in.normal) {
            if(in.permission && !grant(in.permission,now,end,out,true))return false;
            if(!normal_mode(*s) || !normal_mode(*b) || !normal_mode(*d))return fail("native_actual_mode");
            if(!in.permission)return fail("native_permission_missing");
            if(!command(in.commands[0],0,*s,now,end,out) || !command(in.commands[1],1,*b,now,end,out) ||
               !command(in.commands[2],2,*d,now,end,out))return false;
            if(!d->regen_capability || !covers(d->regen_capability->source_time_ns,now,end,age) ||
               !covers(d->regen_capability->input_time_ns,now,end,70000000))return fail("native_capability_interval");
            if(clock_==ClockPolicy::RemoteMonotonic)
                out.exclusive_expiry=std::min({out.exclusive_expiry,d->regen_capability->source_time_ns+age+1,
                                                d->regen_capability->input_time_ns+Time(70000001)});
            out.oldest_dependency=std::min(out.oldest_dependency,d->regen_capability->input_time_ns);
            stop_causal_={s->causal_sequence,b->causal_sequence,d->causal_sequence};
            normal_=true;normal_observed_=now;
        } else {
            if(in.permission && !grant(in.permission,now,end,out,false))return false;
            if(normal_ || out.torque!=0 || !init_mode(*s) || !init_mode(*b) || !init_mode(*d))
                return fail("bootstrap_cannot_drive_or_resume");
        }
        cached_=in.actual;output=out;return true;
    }
    const std::string& error() const {return error_;}
    bool started() const {return started_;}
    // Transport reception continues even when the plant has no release (or an
    // injected pause). This updates only canonical CAN/P05 receiver history;
    // it grants no normal/protective actuation and never changes a source time.
    bool ingest(const Input& in,Time now) {
        if(!error_.empty())return false;
        if(!wall() || !started_ || in.enable!=enable_ || in.service_mask!=255 ||
           in.observed>now || now-in.observed+uncertainty_>4000000)return fail("native_ingress_context");
        for(unsigned i=0;i<8;++i)if(!same(in.release[i],release_[i]))return fail("native_ingress_session");
        can::SteeringFrame sf;can::BrakeFrame bf;can::DriveFrame df;
        if(!actual(in.actual[0],0,sf) || !actual(in.actual[1],1,bf) || !actual(in.actual[2],2,df))return false;
        const auto accepted=can::ActuatorReceiveDecision::Accepted;
        if((!same(in.actual[0],cached_[0]) && steering_->receive(sf,now).decision!=accepted) ||
           (!same(in.actual[1],cached_[1]) && brake_->receive(bf,now).decision!=accepted) ||
           (!same(in.actual[2],cached_[2]) && drive_->receive(df,now).decision!=accepted))return fail("native_ingress_actual_receiver");
        Output unused;
        if(in.permission && !grant(in.permission,now,now,unused,false))return false;
        cached_=in.actual;return true;
    }
private:
    bool wall() const {return clock_==ClockPolicy::HostMonotonic || clock_==ClockPolicy::HostMonotonicStop || clock_==ClockPolicy::RemoteMonotonic;}
    bool fail(const char* why) {if(error_.empty())error_=why;return false;}
    bool covers(Time source,Time now,Time end,Time budget) const {
        return source>=enable_ && source<=now && end>=source && end-source<=budget;
    }
    template<class T> static bool normal_mode(const T& m) {
        return m.origin==can::ActuatorOrigin::NormalPath &&
            (m.local_state==can::ActuatorLocalState::Normal || m.local_state==can::ActuatorLocalState::Degraded);
    }
    template<class T> static bool init_mode(const T& m) {
        return m.origin==can::ActuatorOrigin::NoAcceptedInput && m.local_state==can::ActuatorLocalState::Init;
    }
    template<class T> static bool protection_mode(const T& m) {
        return m.origin==can::ActuatorOrigin::LocalProtection && m.local_state==can::ActuatorLocalState::FailSafe;
    }
    template<class T> std::optional<T> decode(const Packet& p,session::Role from,session::Role to) {
        if(!p){fail("native_owner_packet_missing");return {};}
        const auto m=remote::decode_owner_message(p->bytes.data(),p->size);
        if(!m){fail("native_owner_wire_decode_crc");return {};}
        if(m->clock_domain!=(clock_==ClockPolicy::RemoteMonotonic?0x53444d4f4e4fULL:wall()?0x4d374d4f4e4f3031ULL:domain)) {fail("native_owner_clock_domain");return {};}
        if(m->from!=from || m->to!=to){fail("native_owner_route");return {};}
        if(!std::holds_alternative<T>(m->payload)){fail("native_owner_payload_type");return {};}
        return std::get<T>(m->payload);
    }
    bool authority(const Input& in,Time now,Time end) {
        if(in.release_mask!=255 || in.credit_mask!=255)return fail("native_authority_mask");
        std::optional<session::Plan> plan;
        Time newest_ack=0;
        for(unsigned i=0;i<8;++i) {
            const auto a=decode<session::Ack>(in.release[i],static_cast<session::Role>(i),session::Role::CentralIngress);
            if(!a)return false;
            if(!a->accepted || a->phase!=session::Phase::Release || a->role!=static_cast<session::Role>(i) ||
               a->plan.epoch!=application_ || (wall()?(a->plan.requested_ns<initial_ || a->plan.requested_ns-initial_>=80000000):a->plan.requested_ns!=requested_) ||
               a->plan.prepare_deadline_ns!=a->plan.requested_ns+session::kPrepareBudgetNs || a->plan.enable_ns!=in.enable ||
               a->plan.commit_deadline_ns!=in.enable+session::kInitWindowNs || a->source_ns<in.enable ||
               a->plan.enable_ns<a->plan.requested_ns+session::kInitLeadNs ||
               a->plan.commit_deadline_ns>a->plan.prepare_deadline_ns ||
               a->source_ns>=a->plan.commit_deadline_ns || a->source_ns>now ||
               (plan && !session::same_plan(*plan,a->plan)))return fail("native_release_ack");
            if(started_ && !same(in.release[i],release_[i]))return fail("native_release_mutated");
            plan=a->plan;newest_ack=std::max(newest_ack,a->source_ns);
        }
        std::optional<remote::RunLease> first;
        for(unsigned i=0;i<7;++i) {
            const auto c=decode<remote::RunLease>(in.credit[i],session::Role::CentralIngress,static_cast<session::Role>(i));
            if(!c)return false;
            if(!session::same_plan(*plan,c->plan) || c->source_time_ns<newest_ack || c->source_time_ns>now ||
               c->source_time_ns>UINT64_MAX-60000000 || c->expires_at_ns!=c->source_time_ns+60000000 || c->expires_at_ns<=end ||
               (first && (c->sequence!=first->sequence || c->source_time_ns!=first->source_time_ns || c->expires_at_ns!=first->expires_at_ns)))return fail("native_run_credit");
            if(credit_ && (c->sequence<credit_->sequence || c->source_time_ns<credit_->source_time_ns ||
               ((c->sequence==credit_->sequence)!=(c->source_time_ns==credit_->source_time_ns))))return fail("native_credit_cursor");
            first=c;
        }
        release_=in.release;credit_=first;return true;
    }
    template<class F> bool actual(const Packet& packet,unsigned role,F& frame) {
        const auto feedback=decode<transport::Feedback>(packet,role<2?session::Role::FrontZone:session::Role::RearZone,session::Role::CentralIngress);
        if(!feedback)return false;
        const auto* p=std::get_if<F>(&*feedback);
        if(!p)return fail("native_actual_role");
        frame=*p;return true;
    }
    template<class M> bool command(const Packet& packet,unsigned role,const M& actual,Time now,Time end,Output& out) {
        if(clock_==ClockPolicy::FunctionalSampledActual)end=now;
        const auto q=decode<transport::LeafRequest>(packet,role<2?session::Role::FrontZone:session::Role::RearZone,static_cast<session::Role>(role+2));
        if(!q)return false;
        if(q->epoch!=application_ || q->operation!=transport::LeafOperation::Frame || !q->command)return fail("native_command_context");
        const auto& ctx=*q->command;const auto& parent=ctx.parent;
        std::optional<can::ActuatorMetadata> m;
        std::visit([&](const auto& f) {
            using F=std::decay_t<decltype(f)>;
            if constexpr(std::is_same_v<F,can::SteeringFrame>) {const auto v=can::decode_steering_frame(f);if(role==0 && v && v->kind==can::SteeringFrameKind::Command)m=can::ActuatorMetadata{v->sequence,v->epoch,v->source_time_ns,v->causal_sequence,v->local_state,v->origin};}
            if constexpr(std::is_same_v<F,can::BrakeFrame>) {const auto v=can::decode_brake_frame(f);if(role==1 && v && v->kind==can::BrakeFrameKind::Command)m=*v;}
            if constexpr(std::is_same_v<F,can::DriveFrame>) {const auto v=can::decode_drive_frame(f);if(role==2 && v && v->kind==can::DriveFrameKind::Command)m=*v;}
        },q->frame);
        if(!m || m->epoch!=application_ || m->sequence!=actual.causal_sequence || m->causal_sequence!=parent.sequence ||
           parent.epoch!=application_ || !normal_mode(*m) || !covers(m->source_time_ns,now,end,age) ||
           !covers(parent.source_time_ns,now,end,age) || !covers(ctx.oldest_input_time_ns,now,end,70000000) ||
           ctx.oldest_input_time_ns>parent.source_time_ns || parent.source_time_ns>m->source_time_ns ||
           m->source_time_ns>actual.source_time_ns || ctx.expires_at_ns>parent.expires_at_ns ||
           ctx.expires_at_ns>m->source_time_ns+age+1 || ctx.expires_at_ns>parent.source_time_ns+age+1 ||
           ctx.expires_at_ns>ctx.oldest_input_time_ns+70000001)return fail("native_command_interval_or_causal");
        if (ctx.expires_at_ns <= end)
            return fail(ctx.expires_at_ns > now ? "native_command_expiry_within_interval" : "native_command_interval_or_causal");
        out.parent_sequences[role]=parent.sequence;
        out.oldest_dependency=std::min(out.oldest_dependency,ctx.oldest_input_time_ns);
        out.exclusive_expiry=std::min(out.exclusive_expiry,ctx.expires_at_ns);return true;
    }
    bool grant(const Packet& packet,Time now,Time end,Output& out,bool normal) {
        const auto q=decode<transport::LeafRequest>(packet,session::Role::RearZone,session::Role::Drive);
        if(!q)return false;
        const auto* frame=std::get_if<can::BmsFrame>(&q->frame);
        if(!frame || (normal && !q->parent) || q->epoch!=application_ || q->operation!=transport::LeafOperation::Frame)return fail("native_permission_parent_missing");
        if(!same(packet,permission_packet_) && permission_->receive(*frame,now,q->parent?&*q->parent:nullptr).decision!=can::ActuatorReceiveDecision::Accepted)return fail("native_permission_receiver");
        const auto current=permission_->current_sample(now);
        permission_packet_=packet;
        if(!normal)return true; // consume original inhibit traffic too; never reset RX timeout at arm
        if(!current || !can::bms_permission_allows_normal(*current))return fail("native_permission_unavailable");
        const auto& message=current->message;const auto& grant=std::get<can::BmsDriveGrant>(message.content);
        if(grant.expires_at_ns<=end || q->parent->expires_at_ns<=end ||
           !covers(message.source_time_ns,now,end,50000000) || !covers(grant.input_time_ns,now,end,70000000) ||
           !covers(q->parent->source_time_ns,now,end,50000000))return fail("native_permission_interval");
        out.oldest_dependency=std::min(out.oldest_dependency,grant.input_time_ns);
        if(clock_==ClockPolicy::RemoteMonotonic)
            out.exclusive_expiry=std::min({out.exclusive_expiry,q->parent->expires_at_ns,
                message.source_time_ns+Time(50000001),grant.input_time_ns+Time(70000001),q->parent->source_time_ns+Time(50000001)});
        out.exclusive_expiry=std::min(out.exclusive_expiry,grant.expires_at_ns);return true;
    }
    std::uint32_t application_;Time initial_,grid_origin_,requested_,last_=0,enable_=0,protection_since_=0,normal_observed_=0;bool started_=false,normal_=false;
    StopLeaseState stop_;bool holding_=false;Time stop_observed_=0;std::array<std::uint32_t,3> stop_causal_{};
    ClockPolicy clock_;Time interval_=step,reserve_=0,uncertainty_=0,future_growth_=0;
    std::string error_;
    std::array<Packet,3> cached_;std::array<Packet,8> release_;Packet permission_packet_;
    std::optional<remote::RunLease> credit_;
    std::unique_ptr<can::SteeringReceiver> steering_{new can::SteeringReceiver({can::SteeringFrameKind::Actual,-.3,.3})};
    std::unique_ptr<can::BrakeReceiver> brake_{new can::BrakeReceiver({can::BrakeFrameKind::Actual,0,1500000})};
    std::unique_ptr<can::DriveReceiver> drive_{new can::DriveReceiver({can::DriveFrameKind::Actual,{-200,300},100,200,age,80000000,age,70000000})};
    std::unique_ptr<can::BmsReceiver> permission_{new can::BmsReceiver({can::BmsFrameKind::DrivePermission,{{0,1000},{-3000,3000},{-50,150},100000}})};
};
} // namespace stratadrive::m7_native
