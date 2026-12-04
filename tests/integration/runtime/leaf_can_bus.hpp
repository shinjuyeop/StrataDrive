#pragma once

#include "actuator_socketcan.hpp"
#include "local_owner_transport.hpp"
#include "transport_trace.hpp"

#include <stdexcept>

namespace stratadrive::transport_test {
// Private vCAN segment owned by one Zone. The two distinct sockets exchange
// every encoded CAN frame. Lifecycle and protection retain their typed lanes.
class LeafCanBus {
public:
    using Links = std::array<transport::LeafLink,transport::kLeaves>;

    LeafCanBus(const std::string& interface, Links& zone, Links& leaf,
               unsigned first, unsigned last, transport::TransportTrace& trace,
               transport::Clock* logical_clock=nullptr)
        : zone_socket_(interface,std::nullopt,{.receive_buffer_bytes=std::nullopt,.receive_all=true}),
          leaf_socket_(interface,std::nullopt,{.receive_buffer_bytes=std::nullopt,.receive_all=true}),
          zone_(zone),leaf_(leaf),first_(first),last_(last),trace_(trace),logical_clock_(logical_clock) {}

    bool service(std::uint32_t epoch,bool inject_crc=false) noexcept try {
        for(auto i=first_;i<last_;++i) {
            const auto requested=zone_[i].protection.requested.load();
            if(requested)leaf_[i].protection.request(requested);
            const auto selected=leaf_[i].protection.selected.load();
            if(selected)zone_[i].protection.selected.store(selected);
        }
        if(failed_)return false;
        for(auto i=first_;i<last_;++i) {
            for(std::size_t turn=0;turn<transport::kBudget && receive_command();++turn) {
                auto request=zone_[i].work.pop();
                if(!request)break;
                if(request->operation!=transport::LeafOperation::Frame) {
                    if(!leaf_[i].work.push(*request))return fail();
                    continue;
                }
                auto frame=wire(request->frame);
                if(inject_crc && !injected_ && i==0 && request->command && request->epoch==epoch) {
                    frame.payload[can::kSteeringE2eOffsetBits/8]^=1;
                    injected_=true;
                    transport::trace(&trace_,"socketcan-crc-injected",socketcan::monotonic_time_ns(),i+2,*request);
                }
                if(logical_clock_) {
                    if(logical_clock_->now_ns()>=request->deadline_ns)return fail();
                    zone_socket_.send(frame);
                } else if(!zone_socket_.send_before(frame,request->deadline_ns))return fail();
                transport::trace(&trace_,"socketcan-command-sent",socketcan::monotonic_time_ns(),i+2,*request);
                command_=Command{i,frame.can_id,*request};
            }
            for(std::size_t turn=0;turn<transport::kBudget && receive_feedback(epoch);++turn) {
                auto report=leaf_[i].reports.pop();
                if(!report)break;
                if(const auto* frame=std::get_if<transport::Feedback>(&*report)) {
                    const auto raw=wire(*frame);
                    const auto sent=socketcan::monotonic_time_ns();
                    zone_socket_record("socketcan-feedback-sent",i,epoch,raw.can_id,sent,sent);
                    leaf_socket_.send(raw);
                    feedback_=Feedback{i,raw.can_id,frame->index(),sent};
                } else if(!zone_[i].reports.push(*report))return fail();
            }
            if(failed_)return false;
        }
        receive_command();
        receive_feedback(epoch);
        return !failed_;
    } catch(const std::exception&) {return fail();}

private:
    struct Command {unsigned leaf;std::uint32_t id;transport::LeafRequest metadata;};
    struct Feedback {unsigned leaf;std::uint32_t id;std::size_t type;std::uint64_t sent;};

    bool fail() noexcept {
        if(!failed_) {
            transport::TransportTraceRow row;
            row.stage="socketcan-link-failed";row.time_ns=socketcan::monotonic_time_ns();
            row.peer=first_+2;row.outcome=-1;
            trace_.record(row);
        }
        failed_=true;
        for(auto i=first_;i<last_;++i){zone_[i].work.close();zone_[i].reports.close();}
        return false;
    }
public:
    static socketcan::Frame wire(const transport::Feedback& frame) {
        return std::visit([](const auto& value)->socketcan::Frame {
            using T=std::decay_t<decltype(value)>;
            if constexpr(std::is_same_v<T,zone::ZoneHealthSnapshot>)throw std::runtime_error("not a Leaf CAN frame");
            else return socketcan::to_socketcan(value);
        },frame);
    }
    static transport::Feedback message(std::size_t type,const socketcan::Frame& frame) {
        switch(type) {
        case 0:return socketcan::to_steering(frame);
        case 1:return socketcan::to_brake(frame);
        case 2:return socketcan::to_drive(frame);
        case 3:return socketcan::to_bms(frame);
        default:throw std::runtime_error("unknown Leaf CAN frame type");
        }
    }
private:
    bool receive_command() {
        const auto frame=leaf_socket_.receive();
        if(!command_)return frame?fail():true;
        const auto now=socketcan::monotonic_time_ns();
        if((logical_clock_?logical_clock_->now_ns():now)>=command_->metadata.deadline_ns)return fail();
        if(!frame)return false;
        if(frame->dropped_frames || frame->frame.can_id!=command_->id)return fail();
        auto request=command_->metadata;
        request.frame=message(request.frame.index(),frame->frame);
        const auto i=command_->leaf;
        command_.reset();
        transport::trace(&trace_,"socketcan-command-received",now,i+2,request);
        return leaf_[i].work.push(request) || fail();
    }
    bool receive_feedback(std::uint32_t epoch) {
        const auto frame=zone_socket_.receive();
        if(!feedback_)return frame?fail():true;
        const auto now=socketcan::monotonic_time_ns();
        if(now-feedback_->sent>=transport::kResultBudgetNs)return fail();
        if(!frame)return false;
        if(frame->dropped_frames || frame->frame.can_id!=feedback_->id)return fail();
        const auto item=*feedback_;
        feedback_.reset();
        zone_socket_record("socketcan-feedback-received",item.leaf,epoch,item.id,item.sent,now);
        return zone_[item.leaf].reports.push(message(item.type,frame->frame)) || fail();
    }
    void zone_socket_record(const char* stage,unsigned leaf,std::uint32_t epoch,
                            std::uint32_t id,std::uint64_t sent,std::uint64_t observed) {
        transport::TransportTraceRow row;
        row.stage=stage;row.time_ns=observed;row.epoch=epoch;row.peer=leaf+2;
        row.sent_ns=sent;row.token=id;
        trace_.record(row);
    }
    socketcan::Endpoint zone_socket_,leaf_socket_;
    Links& zone_;
    Links& leaf_;
    unsigned first_,last_;
    transport::TransportTrace& trace_;
    transport::Clock* logical_clock_;
    std::optional<Command> command_;
    std::optional<Feedback> feedback_;
    bool failed_=false,injected_=false;
};
} // namespace stratadrive::transport_test
