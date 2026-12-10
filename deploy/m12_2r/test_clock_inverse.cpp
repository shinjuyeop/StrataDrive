#include "../../tools/carla/m7_nodrive/bounded_clock.hpp"
#include <atomic>
#include <cassert>
#include <iostream>
#include <memory>
#include <thread>
using namespace stratadrive::clock_bridge;
// Pin a publication while another thread appends. Re-reading the pinned
// generation must yield exactly the original bounds and original source.
static void concurrent_publications() {
    auto history=std::make_unique<History>();
    std::atomic<bool> started{false};
    constexpr unsigned samples=10000;
    std::thread reader([&] {
        started=true;
        unsigned seen=0;
        while(seen<samples) {
            auto n=history->snapshot();
            if(!n) continue;
            const auto t=1000000ULL*n;
            Range bounds;
            assert(history->bounds(t,n,bounds) && bounds.low==t+n && bounds.high==t+n+10);
            assert(history->source(t,n)==t+n);
            if(seen) assert(history->source(seen*1000000ULL,seen)==seen*1000000ULL+seen);
            seen=n;
        }
    });
    while(!started) std::this_thread::yield();
    for(unsigned i=1;i<=samples;++i)
        assert(history->append({1000000ULL*i,i,i+10,0}));
    reader.join();
}

static void deadline_capacity() {
    auto h=std::make_unique<History>();
    assert(h->append({1000000,0,0,0}));
    DeadlineLedger ledger;
    for(Time i=0;i<256;++i) assert(ledger.resolve(2000000+i,1000000,*h,1).host);
    assert(!ledger.resolve(2000256,1000000,*h,1).host);
    assert(!ledger.resolve(2000000,3000000,*h,1).host);
    assert(ledger.resolve(4000000,3000000,*h,1).host);
}

static void certified_peer_deadline() {
    constexpr Time at = 2000000000;
    const Generation narrow{at, -300000, 300000, 0};
    Range range;
    assert(narrow.bounds(at + second - 1, range));
    assert(narrow.conservative_peer_deadline() == range.low);

    const Generation wider{at, -900000, 900000, at + 1000000};
    constexpr Time last_certified = at + 916666666;
    assert(wider.bounds(at + 10000000, range));
    assert(!wider.bounds(at + second - 1, range));
    assert(wider.bounds(last_certified, range));
    assert(wider.conservative_peer_deadline() == range.low);
    assert(!wider.bounds(last_certified + 1, range));

    const Generation invalid{at, -2000001, 2000000, 0};
    assert(!invalid.conservative_peer_deadline());
}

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
    concurrent_publications();
    deadline_capacity();
    certified_peer_deadline();
    std::cout<<"native inverse, immutable deadlines, large epoch and coherent publication passed\n";
}
