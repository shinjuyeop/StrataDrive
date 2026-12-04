#include "actuator_electrical.hpp"
#include <charconv>
#include <iostream>
#include <string_view>

int main(int argc,char** argv) {
    try {
        if(argc==3 && std::string_view(argv[1])=="--recover-ledger") {
            stratadrive::m7_external::audit_latched_plant(argv[2],std::cout);
            return 0;
        }
        if(argc!=2)throw std::runtime_error("expected connected plant descriptor");
        const std::string_view text(argv[1]);
        int fd=-1;
        const auto [end,error]=std::from_chars(text.data(),text.data()+text.size(),fd);
        if(error!=std::errc{} || end!=text.data()+text.size() || fd<3)
            throw std::runtime_error("invalid plant descriptor");
        stratadrive::m7_external::serve_remote_plant(fd);
        return 0;
    } catch(const std::exception& e) {
        std::cerr<<e.what()<<'\n';
        return 1;
    }
}
