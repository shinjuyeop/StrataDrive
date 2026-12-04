#include "sim_someip.hpp"
#include "../../../../interfaces/someip/owner_transport.hpp"

#include <algorithm>
#include <cstdio>
#include <filesystem>
#include <iostream>
#include <unistd.h>

namespace stratadrive::m7_functional {
using Role=session::Role;
using someip::Ecu;
using someip::check;
namespace {
Role zone_role(unsigned i) {return i?Role::RearZone:Role::FrontZone;}
unsigned index(Role role) {
    if(role==Role::CentralIngress)return 0;
    return someip::owns_role(Ecu::Front,role)?1:2;
}

// The SDK logs while reading its configuration, before console=false takes
// effect. At this point the fixture has not started emitting barrier JSON.
class BootstrapLog {
public:
    BootstrapLog():saved_(::dup(STDOUT_FILENO)) {
        if(saved_<0)throw std::runtime_error("save native proof output");
        if(::dup2(STDERR_FILENO,STDOUT_FILENO)<0) {
            ::close(saved_);
            throw std::runtime_error("redirect SDK bootstrap output");
        }
    }
    ~BootstrapLog() {
        std::cout.flush();
        std::fflush(stdout);
        ::dup2(saved_,STDOUT_FILENO);
        ::close(saved_);
    }
    BootstrapLog(const BootstrapLog&)=delete;
    BootstrapLog& operator=(const BootstrapLog&)=delete;
private:
    int saved_;
};
}

class SimSomeIp::Transport {
public:
    Transport(const std::string& directory,std::uint64_t domain,std::uint64_t start)
        :logical(start),domain(domain) {
        const BootstrapLog log;
        constexpr std::array<Ecu,3> roles{Ecu::Central,Ecu::Front,Ecu::Rear};
        constexpr std::array<const char*,3> names{"central","front","rear"};
        for(unsigned i=0;i<roles.size();++i) {
            const auto path=std::filesystem::path(directory)/(std::string(names[i])+".someip.csv");
            app[i]=std::make_unique<someip::Transport>(roles[i],true,path.string(),262144,domain,
                [this]{return logical.load(std::memory_order_acquire);});
            app[i]->start();
        }
        const auto until=someip::now()+5'000'000'000;
        while(someip::now()<until) {
            for(auto& node:app)node->probe_peer();
            if(std::all_of(app.begin(),app.end(),[](const auto& node){return node->ready==node->ready_mask();}))return;
            std::this_thread::sleep_for(std::chrono::milliseconds(30));
        }
        throw std::runtime_error("SOME/IP CARLA endpoints were not discovered");
    }

    std::atomic<std::uint64_t> logical;
    const std::uint64_t domain;
    std::array<std::unique_ptr<someip::Transport>,3> app;
    std::array<std::optional<remote::ProtectionRequest>,2> protection;
    std::uint64_t token=0;
};

SimSomeIp::SimSomeIp(const std::string& evidence,std::uint64_t domain,std::uint64_t start)
    :transport_(std::make_unique<Transport>(evidence,domain,start)) {}
SimSomeIp::~SimSomeIp()=default;
void SimSomeIp::set_clock(std::uint64_t time) {transport_->logical.store(time,std::memory_order_release);}

remote::OwnerMessage SimSomeIp::deliver(const remote::OwnerMessage& message) {
    auto& from=*transport_->app[index(message.from)];
    auto& to=*transport_->app[index(message.to)];
    const auto lane=(someip::priority_lane(someip::method(message.payload))?1U:0U)+
        (message.to==Role::CentralIngress && index(message.from)==2?2U:0U);
    if(!from.send(message))throw std::runtime_error("SOME/IP CARLA owner egress");
    const auto deadline=someip::now()+300'000'000;
    while(someip::now()<deadline && !from.overflow && !to.overflow) {
        if(auto received=to.pop(lane)) {
            const auto original=remote::encode_owner_message(message);
            const auto observed=remote::encode_owner_message(*received);
            check(original && observed && original->size==observed->size &&
                original->bytes==observed->bytes,"SOME/IP changed original owner message");
            if(const auto* ack=std::get_if<session::Ack>(&received->payload);
               ack && ack->accepted && ack->phase==session::Phase::Initialize)
                from.initialized_epoch[static_cast<unsigned>(received->from)].store(ack->plan.epoch);
            return *received;
        }
        to.wait_for_ingress(std::chrono::microseconds(200));
    }
    throw std::runtime_error("SOME/IP CARLA owner ingress deadline");
}

void SimSomeIp::to_zone(unsigned zone,transport::ZoneLink& central,transport::ZoneLink& local) {
    const auto role=zone_role(zone);
    const auto requested=central.protection.requested.load();
    auto& previous=transport_->protection[zone];
    if(requested && (!previous || requested>previous->epoch)) {
        const auto now=transport_->logical.load();
        const remote::ProtectionRequest request{requested,++transport_->token,now,now+transport::kResultBudgetNs};
        const auto received=deliver({Role::CentralIngress,role,transport_->domain,request});
        previous=std::get<remote::ProtectionRequest>(received.payload);
        local.protection.request(previous->epoch);
    }
    for(std::size_t i=0;i<transport::kBudget;++i) {
        auto work=central.work.pop();
        if(!work)break;
        const auto received=deliver({Role::CentralIngress,role,transport_->domain,*work});
        check(local.work.push(std::get<transport::ZoneRequest>(received.payload)),"SOME/IP Zone command FIFO");
    }
}

void SimSomeIp::from_zone(unsigned zone,transport::ZoneLink& local,transport::ZoneLink& central) {
    const auto role=zone_role(zone);
    const auto& protection=transport_->protection[zone];
    if(protection && local.protection.acknowledged(protection->epoch) &&
       !central.protection.acknowledged(protection->epoch)) {
        const auto now=transport_->logical.load();
        if(now<protection->deadline_ns) {
            const auto result=deliver({role,Role::CentralIngress,transport_->domain,remote::ProtectionAck{*protection,now,true}});
            const auto& ack=std::get<remote::ProtectionAck>(result.payload);
            if(ack.selected)central.protection.selected.store(ack.request.epoch);
        }
    }
    for(std::size_t i=0;i<transport::kBudget;++i) {
        auto result=local.results.pop();
        if(!result)break;
        const auto received=deliver({role,Role::CentralIngress,transport_->domain,*result});
        check(central.results.push(std::get<transport::TxResult>(received.payload)),"SOME/IP Central result FIFO");
    }
    for(std::size_t i=0;i<transport::kBudget;++i) {
        auto feedback=local.feedback.pop();
        if(!feedback)break;
        const auto received=deliver({role,Role::CentralIngress,transport_->domain,*feedback});
        check(central.feedback.push(std::get<transport::Feedback>(received.payload)),"SOME/IP Central feedback FIFO");
    }
}
}
