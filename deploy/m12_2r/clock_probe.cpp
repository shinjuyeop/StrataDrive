// Independent native replay. Each output row describes the result after that exchange.
#include "../../tools/carla/m7_nodrive/bounded_clock.hpp"
#include <iostream>

int main() {
    using namespace stratadrive::clock_bridge;
    Filter filter;
    History history;
    Exchange e;
    while(std::cin>>e.a>>e.b>>e.c>>e.d) {
        auto update=filter.observe(e);
        if(update==Update::published && !history.append(filter.published)) return 2;
        std::cout<<int(update)<<' '<<history.snapshot();
        if(!filter.closed && history.snapshot()) {
            Range r;
            if(!history.bounds(e.d,history.snapshot(),r)) return 3;
            std::cout<<' '<<r.low<<' '<<r.high;
        }
        std::cout<<'\n';
        if(filter.closed) break;
    }
}
