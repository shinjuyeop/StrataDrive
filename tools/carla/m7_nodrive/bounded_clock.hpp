#pragma once
#include <algorithm>
#include <cstdint>
#include <limits>

namespace stratadrive { namespace clock_bridge {

using Time = std::uint64_t;
using Wide = __int128;
constexpr Time second = 1000000000, limit = 4000000;
constexpr Time max_time = std::numeric_limits<std::int64_t>::max();
inline Wide spread(Time distance) { return (Wide(distance)*1200+999999)/1000000; }

struct Range { Time low=0, high=0; };
struct Exchange { Time a=0,b=0,c=0,d=0; };
struct Generation {
    Time at=0;
    std::int64_t low=0, high=0;
    Time upper_floor=0;
    bool bounds(Time host, Range& out) const {
        if(!at || host<at || host>max_time || host-at>=second) return false;
        const auto drift=spread(host-at);
        const Wide left=Wide(host)+low-drift;
        const Wide right=std::max(Wide(upper_floor),Wide(host)+high+drift);
        if(left<=0 || right<left || right>max_time || right-left>limit) return false;
        out={Time(left),Time(right)};
        return true;
    }
    Time conservative_peer_deadline() const {
        Range range;
        if (!bounds(at, range))
            return 0;
        auto certified = at;
        auto end = std::min(max_time, at + second - 1);
        if (bounds(end, range))
            return range.low;

        // The carried upper floor can only narrow with time. Once the
        // widening drift bound fails, this generation stays uncertifiable.
        while (certified + 1 < end) {
            const auto middle = certified + (end - certified) / 2;
            if (bounds(middle, range))
                certified = middle;
            else
                end = middle;
        }
        return bounds(certified, range) ? range.low : 0;
    }
};

enum class Update { waiting, published, malformed, stale, inconsistent, range, capacity };
struct Filter {
    Generation latent{}, published{};
    Time count=0;
    bool closed=false;
    Update stop(Update reason) {closed=true; return reason;}
    Update observe(const Exchange& e) {
        if(closed || !e.a || e.a<latent.at || e.a>e.d || e.d>max_time ||
           !e.b || e.b>e.c || e.c>max_time || Wide(e.c-e.b)>Wide(e.d-e.a)+spread(e.d-e.a))
            return stop(Update::malformed);
        Range prior;
        if(published.at && !published.bounds(e.d,prior)) return stop(Update::stale);
        const Wide upper_a=Wide(e.b)-e.a, measured_high=upper_a+spread(e.d-e.a);
        Wide high=measured_high, low=Wide(e.c)-e.d;
        if(latent.at) {
            if(Wide(latent.low)-spread(e.a-latent.at)>upper_a) return stop(Update::inconsistent);
            high=std::min(high,Wide(latent.high)+spread(e.d-latent.at));
            low=std::max(low,Wide(latent.low)-spread(e.d-latent.at));
        }
        if(published.at) low=std::max(low,Wide(prior.low)-e.d);
        if(low>high) return stop(Update::inconsistent);
        if(high>max_time) high=max_time; // positive signed timestamps bound the offset
        latent={e.d,static_cast<std::int64_t>(low),static_cast<std::int64_t>(high),prior.high};
        ++count;
        if(count<8 || (!published.at && high-low>2000000) ||
           (published.at && measured_high-(Wide(e.c)-e.d)>limit)) return Update::waiting;
        Range current;
        if(!latent.bounds(e.d,current)) return stop(Update::range);
        published=latent;
        return Update::published;
    }
};

// Single writer, append-only for a binding. A count acquired once pins every
// field of each visible generation, including for readers on another process.
struct History {
    static constexpr unsigned capacity=65536;
    Generation entries[capacity]{};
    unsigned size=0;
    bool append(const Generation& g) {
        const auto n=__atomic_load_n(&size,__ATOMIC_RELAXED);
        if(n>=capacity || (n && entries[n-1].at>=g.at)) return false;
        entries[n]=g;
        __atomic_store_n(&size,n+1,__ATOMIC_RELEASE);
        return true;
    }
    unsigned snapshot() const { return __atomic_load_n(&size,__ATOMIC_ACQUIRE); }
    unsigned index(Time host,unsigned n) const {
        unsigned first=0,last=n;
        while(first<last) {
            auto mid=first+(last-first)/2;
            if(entries[mid].at<=host) first=mid+1;
            else last=mid;
        }
        return first;
    }
    bool bounds(Time host,unsigned n,Range& out) const {
        auto i=index(host,n);
        return i && entries[i-1].bounds(host,out);
    }
    Time source(Time host,unsigned n) const {
        if(!n || !host) return 0;
        Range r;
        if(host>=entries[0].at) return bounds(host,n,r)?r.low:0;
        const auto& g=entries[0];
        const auto age=g.at-host;
        const auto low=Wide(host)+g.low-spread(age);
        if(age>=second || Wide(g.high)-g.low+2*spread(age)>limit || low<=0) return 0;
        return Time(low);
    }
    bool interval(Time start,Time end,unsigned n,Range& out) const {
        Range left,right;
        if(end<start || !bounds(start,n,left) || !bounds(end,n,right)) return false;
        for(auto i=index(start,n);i<index(end,n);++i) {
            Range before;
            if(!entries[i-1].bounds(entries[i].at-1,before)) return false;
        }
        out={left.low,right.high};
        return true;
    }
    // First Host instant the upper bound reaches nx. Past crossings are
    // immutable because every entry and its effective boundary is immutable.
    Time first_host(Time nx,unsigned n) const {
        if(!nx || !n) return 0;
        unsigned first=0,last=n;
        while(first<last) {
            const auto mid=first+(last-first)/2;
            Range at;
            if(!entries[mid].bounds(entries[mid].at,at)) return 0;
            if(at.high>=nx) last=mid;
            else first=mid+1;
        }
        if(first==0) {
            // A proof or coil may have been issued shortly before startup.
            // Use the earliest generation only, including backwards rate spread.
            const auto& g=entries[0];
            const auto offset=Wide(g.at)+g.high-nx;
            if(offset<0 || offset>=second) return 0;
            Time back=Time((offset*1000000+999999)/998800)+2;
            if(back>=g.at || back>=second || Wide(g.high)-g.low+2*spread(back)>limit) return 0;
            Time lo=g.at-back,hi=g.at;
            while(lo<hi) {
                auto mid=lo+(hi-lo)/2;
                if(Wide(mid)+g.high+spread(g.at-mid)>=nx) hi=mid;
                else lo=mid+1;
            }
            return lo;
        }
        const auto& g=entries[first-1];
        Time begin=g.at, end=first<n ? entries[first].at-1 : g.at+second-1;
        // Unit slope plus a nonnegative outward clock drift ensures a
        // crossing by this bound if the generation remains certified.
        Range anchor;
        if(!g.bounds(begin,anchor)) return 0;
        end=std::min(end,begin+(nx-anchor.high)+(g.upper_floor>begin+Wide(g.high) ?
                     Time(g.upper_floor-begin-Wide(g.high)) : 0));
        Range r;
        if(!g.bounds(end,r)) {
            Time valid=begin, invalid=end;
            while(valid+1<invalid) {
                auto mid=valid+(invalid-valid)/2;
                if(g.bounds(mid,r)) valid=mid;
                else invalid=mid;
            }
            end=valid;
        }
        if(!g.bounds(end,r) || r.high<nx) return first<n ? entries[first].at : 0;
        while(begin<end) {
            auto mid=begin+(end-begin)/2;
            g.bounds(mid,r);
            if(r.high>=nx) end=mid;
            else begin=mid+1;
        }
        return begin;
    }
    bool inverse(Time nx,Time start,Time end,unsigned n,bool earliest,Time& host) const {
        Range r;
        if(!interval(start,end,n,r) || nx<r.low || nx>r.high) return false;
        while(start<end) {
            auto mid=start+(end-start+!earliest)/2;
            if(!bounds(mid,n,r)) return false;
            if(earliest) {
                if(r.high>=nx) end=mid;
                else start=mid+1;
            } else {
                if(r.low<=nx) start=mid;
                else end=mid-1;
            }
        }
        host=start;
        return true;
    }
};

// One ledger per authority session. An NX deadline first acquires a Host cap
// when actually projected. Retire entries only after the independent lower
// NX bound proves their original deadline has already elapsed.
struct DeadlineLedger {
    struct Entry { Time nx=0, host=0; unsigned generation=0; };
    Entry assigned[256]{};
    Entry resolve(Time nx,Time now,const History& history,unsigned count) {
        Range current;
        if(!history.bounds(now,count,current) || !nx || nx<=current.low) return {};
        const Time cap=history.first_host(nx,count);
        if(!cap) return {};
        Entry* free=nullptr;
        for(auto& entry:assigned) {
            if(entry.nx==nx) {
                if(cap<entry.host) {entry.host=cap;entry.generation=count;}
                return entry;
            }
            if(!free && entry.nx<=current.low) free=&entry;
        }
        if(!free) return {};
        *free={nx,cap,count};
        return *free;
    }
};

} }
