// Retained original wall service timestamps and solver receipts, no live claim.
#include "wall_rig.hpp"
#include "wall_startup_trace.hpp"
#include "wall_drive_fault_trace.hpp"
#include <fstream>
#include <iostream>
#include <sstream>
using namespace stratadrive;
using namespace m7_functional;
int main(int argc,char** argv) {
    try {
        Time stop_at=0, rejoin_at=0, second_at=0;
        WitnessedPedestrian pedestrian{},second{};
        if(argc==9 && std::string(argv[7])=="--pedestrian-stop") {
            std::ifstream event(argv[8]);
            if(!(event>>stop_at>>pedestrian.epoch>>pedestrian.physical_frame>>pedestrian.renderer_frame
                 >>pedestrian.source_ns>>pedestrian.acquired_ns>>pedestrian.callback_ns>>pedestrian.state_received_ns
                 >>rejoin_at) || !stop_at)throw std::runtime_error("original witnessed stop required");
            if(event>>second_at) {
                if(!rejoin_at || second_at<=rejoin_at || !(event>>second.epoch>>second.physical_frame>>
                   second.renderer_frame>>second.source_ns>>second.acquired_ns>>second.callback_ns>>
                   second.state_received_ns) || second.epoch!=43)throw std::runtime_error("invalid recovered stop");
            }
            argc-=2;
        }
        Time source_loss_at=0;
        if (argc==9 && std::string(argv[7])=="--physical-source-loss-ns") {
            source_loss_at=std::stoull(argv[8]);
            if (!source_loss_at) throw std::runtime_error("original source loss service required");
            argc-=2;
        }
        if(argc<4 || argc>7)throw std::runtime_error("input scenario output-prefix [5|10 model step ms] [30|300 endurance seconds] [30|50 HV dependency ms]");
        const Time step=argc>=5?std::stoull(argv[4])*ms:10*ms;
        unsigned endurance=0;
        if(argc>=6) {
            const std::string value(argv[5]);
            if(value!="30" && value!="300")throw std::runtime_error("endurance duration");
            endurance=value=="30"?30:300;
        }
        if(step!=5*ms && step!=10*ms)throw std::runtime_error("model step");
        const Time hv_dependency=argc==7?std::stoull(argv[6])*ms:30*ms;
        if(hv_dependency!=30*ms && !(step==5*ms && hv_dependency==50*ms))throw std::runtime_error("wall HV policy");
        std::ifstream input(argv[1]),scenario(argv[2]);Time initial,model;std::uint32_t actor;
        if(!(input>>initial>>model>>actor))throw std::runtime_error("replay identity");
        WallRig rig({1,42,7},actor,initial,model,step,hv_dependency,endurance);
        std::vector<RequestPhase> phases;std::string line;
        while(std::getline(scenario,line)) {
            if(line.empty() || line[0]=='#')continue;
            RequestPhase p{};unsigned hold;std::istringstream s(line);
            if(!(s>>p.end_ms>>p.acceleration>>p.curvature>>p.braking>>hold))throw std::runtime_error("profile");
            p.hold=hold;phases.push_back(p);
        }
        rig.request_profile(phases);
        std::ofstream csv(std::string(argv[3])+".csv");
        csv<<"now,energy_end,wheel_source,protection,armed,hv_source,hv_dependency\n";
        Time now;unsigned present;WallReport r;std::size_t calls=0;
        bool injected=false;
        while(input>>now>>present) {
            if(present>1)throw std::runtime_error("presence");
            std::optional<WallReceipt> receipt;
            if(present) {
                m7_external::CarlaWork c;auto& w=c.work;unsigned sleeping,coils;std::array<double,4> omega;
                if(!(input>>w.frame>>w.begin>>w.end>>c.applied>>c.acquired_begin>>c.acquired_end>>c.oldest>>c.coil_source
                    >>coils>>sleeping>>w.torque>>w.dt>>w.wheel.value))throw std::runtime_error("receipt");
                if(coils>15 || sleeping>1)throw std::runtime_error("receipt flags");
                for(auto& value:omega)if(!(input>>value))throw std::runtime_error("omega");
                for(auto& value:w.rear_mean)if(!(input>>value))throw std::runtime_error("means");
                c.coils={{bool(coils&1),bool(coils&2),bool(coils&4)},bool(coils&8)};
                w.sleeping=sleeping;w.oldest=w.begin;w.wheel.identity={7,static_cast<std::uint32_t>(w.frame-1),w.begin};w.wheel.input_time_ns=w.begin;
                receipt=WallReceipt{{actor,w.frame,c.acquired_begin,omega},w,wall_domain,c};
            }
            if (source_loss_at && now==source_loss_at) {
                rig.protect("physical scene source transport lost");
                injected=true;
            }
            if(rejoin_at && now==rejoin_at)rig.reinitialize(43,now);
            std::optional<WitnessedPedestrian> input;
            if(now==stop_at)input=pedestrian;
            if(now==second_at)input=second;
            r=rig.service(now,receipt,input);++calls;const auto& n=r.native;
            csv<<now<<','<<(n.electrical?n.electrical->end:0)<<','<<(n.sensor_wheel?n.sensor_wheel->source:0)
               <<','<<r.protected_at<<','<<n.armed<<','<<n.hv_source<<','<<n.hv_dependency<<'\n';
        }
        if(stop_at && (!rig.stop_admission() || rig.stop_admission()->service_ns!=stop_at))
            throw std::runtime_error("witnessed stop not accepted at original service");
        if(second_at && (!rig.stop_admission(43) || rig.stop_admission(43)->service_ns!=second_at))
            throw std::runtime_error("recovered stop not accepted at original service");
        if(source_loss_at && !injected) throw std::runtime_error("unmatched original source loss service");
        if(!input.eof())throw std::runtime_error("replay parse");
        std::ofstream out(std::string(argv[3])+".json");
        out<<"{\"calls\":"<<calls<<",\"first_fault\":\""<<r.reason<<"\",\"protected_at\":"<<r.protected_at<<",\"startup\":";
        write_startup_observations(out,rig.startup_observations());out<<"}\n";
        std::ofstream drive_fault(std::string(argv[3])+"-drive-fault.json");
        write_drive_fault(drive_fault,rig.drive_fault_observation());
        if(!drive_fault)throw std::runtime_error("drive fault trace write");
        if(!out || !csv)throw std::runtime_error("replay output");
    }catch(const std::exception& e){std::cerr<<e.what()<<'\n';return 1;}
}
