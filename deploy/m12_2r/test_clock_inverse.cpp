#include "../../tools/carla/m7_nodrive/bounded_clock.hpp"
#include <cassert>
#include <iostream>
#include <memory>
using namespace stratadrive::clock_bridge;
int main() {
    auto h=std::make_unique<History>();
    Filter f;
    constexpr Time host=8000000000000000000ULL, nx=700000000000000000ULL;
    for(unsigned i=0;i<32;++i) {
        const Time t=host+i*50000000, base=nx+i*50000000;
        const Exchange e{t,base+(i%2?1000:80000),base+90000,t+100000};
        const auto decision=f.observe(e);
        if(i<7){assert(decision==Update::waiting); continue;}
        assert(decision==Update::published && h->append(f.published));
        const auto n=h->snapshot();
        for(unsigned j=1;j<1000;++j) {
            const auto future=e.d+j*1000, target=nx+(future-host);
            Range r;
            assert(h->bounds(future,n,r) && r.low<=target && target<=r.high);
            Time first,last;
            assert(h->inverse(target,e.d,future+200000,n,true,first));
            assert(h->inverse(target,e.d,future+200000,n,false,last));
            const auto mapped=h->first_host(target,n);
            if(target>f.published.upper_floor && target>nx+(h->entries[0].at-host)+200000) {
                assert(mapped && mapped<=future && first==std::max(e.d,mapped));
                assert(last>=future);
                DeadlineLedger ledger;
                auto prior=n>1?ledger.resolve(target,e.d-50000000,*h,n-1):DeadlineLedger::Entry{};
                auto cap=ledger.resolve(target,e.d,*h,n).host;
                assert(cap && cap<=mapped);
                if(prior.host) assert(cap<=prior.host);
            }
        }
    }
    std::cout<<"native inverse, conservative expiry and large epoch passed\n";
}
