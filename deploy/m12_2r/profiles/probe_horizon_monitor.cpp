#include "native_execution_watch.hpp"
#include <iostream>
using namespace stratadrive::simulation;
int main(int argc,char**argv) {
    if(argc!=2||!streaming_watch()||!bounded_execution_continuity())return 2;
    namespace rt=runtime_support;
    const std::string base=argv[1];
    if(!std::filesystem::create_directories(base+"/sil-io"))return 3;
    const auto file=base+"/sil-io/watch";
    NativeWatchChannel shared(file,true);
    const auto first=rt::now_ns()+25000000;
    std::atomic<unsigned> checks{0},trips{0};
    std::atomic<NativeWatchShared*> observer{nullptr};
    NativeExecutionWatch w(file,1,first-100000000,300000000,false,[&](auto){++trips;},[&]{
        auto at=rt::now_ns();
        if(at<first || ++checks!=1)return;
        // Hold the first real poll until the owner actually commits the cutoff.
        while(rt::now_ns()<first+10000000) {
            auto* s=observer.load();
            if(s && s->quiesced.load())break;
            std::this_thread::yield();
        }
    });
    observer.store(&shared.get());
    for(unsigned i=0;i<2;++i) {
        const auto release=first+i*native_period;
        rt::sleep_until(release);
        auto cpu=w.m4_cpu();
        auto slot=w.begin(release);
        w.finish(slot,cpu);
    }
    w.stop();
    auto cutoff=shared.get().quiesced.load();
    w.write(base+"/trial");
    if(cutoff!=shared.get().quiesced.load())return 4;
    std::cout<<base<<' '<<cutoff-first-native_period<<' '<<checks<<' '<<trips<<'\n';
}
