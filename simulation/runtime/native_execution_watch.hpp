#pragma once
// Linux Host execution bridge. No scenario, fault injection or test verdict here.
#include "m4_execution_watch.hpp"
#include "rolling_execution_watch.hpp"
#include "execution_continuity.hpp"
#include "runtime_support.hpp"
#include <atomic>
#include <functional>
#include <string_view>
#include <memory>
#include <thread>
#include <fcntl.h>
#include <sys/mman.h>
#include <sys/stat.h>

namespace stratadrive::simulation {
inline constexpr std::size_t kNativeWatchSlots=10000;
inline bool bounded_execution_continuity() {
    const auto matches = [](const char* name, std::string_view expected) {
        const auto* value = std::getenv(name);
        return value && value == expected;
    };
    return streaming_watch() && matches("STRATADRIVE_M12_TIMING_PROFILE", "bounded-v1") &&
           matches("STRATADRIVE_CARLA_PLANT", "1") && matches("STRATADRIVE_TARGET_MPS", "0.5") &&
           matches("STRATADRIVE_BOUNDED_CLOCK", "1");
}
inline std::uint64_t native_control_continuity_limit() {
    const auto* profile = std::getenv("STRATADRIVE_M13_EXECUTION");
    return bounded_execution_continuity() && profile && std::string_view(profile) == "service-v2"
        ? 20000000 : control_continuity_ns;
}
struct NativeWatchShared {
    std::atomic<std::uint64_t> generation{0},enable{0},stop{0},quiesced{0};
    std::atomic<std::uint32_t> epoch{0},fault_epoch{0};
    std::atomic<std::uint64_t> fault_ns{0},fault_deadline{0};
    std::array<std::atomic<std::uint64_t>,kNativeWatchSlots> finished{},detected{};
};
struct NativeWatchBoundedMapping {
    NativeWatchShared shared;
    ExecutionContinuity owner_progress, monitor_progress;
};
inline std::uint32_t watch_continuity(NativeWatchBoundedMapping& mapping, std::uint64_t generation,
                                      std::uint64_t now, bool observe_monitor,
                                      std::uint64_t owner_limit = control_continuity_ns) {
    auto& state = mapping.shared;
    const auto start = state.enable.load();
    const auto quiesced = state.quiesced.load();
    const auto through = std::min(now, quiesced ? std::min(quiesced, state.stop.load()) : state.stop.load());
    const auto owner = mapping.owner_progress.missed(through, start, owner_limit);
    const auto monitor = observe_monitor ? mapping.monitor_progress.missed(through, start, monitor_continuity_ns) : 0;
    if (generation != state.generation.load(std::memory_order_acquire)) return 0;
    if (owner || monitor) {
        const auto deadline = owner && monitor ? std::min(owner, monitor) : owner ? owner : monitor;
        std::uint64_t unset = 0;
        if (state.fault_deadline.compare_exchange_strong(unset, deadline)) state.fault_ns = now;
        state.fault_epoch = state.epoch.load();
    }
    return state.fault_epoch.load();
}
// One writer per progress slot; atomic, lock-free Linux mmap observations. No
// cross-process C++ ownership or controller state. This is a Host-only contract.
class NativeWatchChannel {
    int fd_ = -1;
    NativeWatchShared* data_ = nullptr;
    NativeWatchBoundedMapping* bounded_ = nullptr;
    std::size_t size_ = 0;
    const std::uint64_t owner_limit_ = native_control_continuity_limit();
public:
    explicit NativeWatchChannel(const std::string& path, bool create = false) {
        fd_ = ::open(path.c_str(), O_RDWR | O_CLOEXEC | (create ? O_CREAT | O_EXCL : 0), 0600);
        if (fd_ < 0) throw std::system_error(errno, std::generic_category(), "watch channel open");
        const bool bounded = bounded_execution_continuity();
        size_ = bounded ? sizeof(NativeWatchBoundedMapping) : sizeof(NativeWatchShared);
        struct stat status{};
        if ((create && ftruncate(fd_, size_)) || fstat(fd_, &status) || status.st_size != off_t(size_)) {
            ::close(fd_);
            throw std::runtime_error("watch channel profile or size mismatch");
        }
        auto* p = mmap(nullptr, size_, PROT_READ | PROT_WRITE, MAP_SHARED, fd_, 0);
        if (p == MAP_FAILED) {
            const int error = errno;
            ::close(fd_);
            throw std::system_error(error, std::generic_category(), "watch mmap");
        }
        if (bounded) {
            bounded_ = create ? new(p) NativeWatchBoundedMapping{} : static_cast<NativeWatchBoundedMapping*>(p);
            data_ = &bounded_->shared;
        } else {
            data_ = create ? new(p) NativeWatchShared{} : static_cast<NativeWatchShared*>(p);
        }
        static_assert(std::atomic<std::uint64_t>::is_always_lock_free);
        static_assert(std::atomic<std::uint32_t>::is_always_lock_free);
    }
    NativeWatchShared& get() { return *data_; }
    NativeWatchBoundedMapping* bounded() { return bounded_; }
    std::uint64_t owner_limit() const { return owner_limit_; }
    ~NativeWatchChannel() { munmap(data_, size_); ::close(fd_); }
    NativeWatchChannel(const NativeWatchChannel&) = delete;
};
class NativeMonitorObserver {
    NativeWatchChannel channel_;std::uint64_t generation_=0;std::size_t cursor_=0;
    std::unique_ptr<runtime::TaskSchedule> schedule_;std::unique_ptr<runtime::DeadlineMonitor> monitor_;
public:
    explicit NativeMonitorObserver(const std::string& path):channel_(path){}
    std::uint32_t poll(std::uint64_t now) {
        auto& s=channel_.get();const auto gen=s.generation.load(std::memory_order_acquire);
        if(!gen)return 0;
        if (auto* bounded = channel_.bounded()) return watch_continuity(*bounded, gen, now, true, channel_.owner_limit());
        if(streaming_watch()){
            if(gen!=generation_){generation_=gen;cursor_=0;}
            const auto enable=s.enable.load(),stop=s.stop.load(),q=s.quiesced.load();
            const auto until=q?std::min(now,q):now;
            for(;;) {
                const auto release=enable+cursor_*native_period;
                if(release>=stop || release+native_deadline>until)break;
                const auto finished=s.finished[cursor_++%kNativeWatchSlots].load(std::memory_order_acquire);
                if(finished>=release && finished<=release+native_deadline)continue;
                if(gen!=s.generation.load(std::memory_order_acquire))return 0;
                if(!s.fault_ns.load()){s.fault_deadline=release+native_deadline;s.fault_ns=now;}
                s.fault_epoch=s.epoch.load();break;
            }
            return s.fault_epoch.load();
        }
        if(gen!=generation_) {
            const auto enable=s.enable.load(),stop=s.stop.load();
            if(stop<enable+20000000)return 0;
            schedule_=std::make_unique<runtime::TaskSchedule>(runtime::TaskScheduleConfig{enable,2000000,4000000,static_cast<std::size_t>((stop-enable-20000000)/2000000+1)});
            monitor_=std::make_unique<runtime::DeadlineMonitor>(*schedule_);generation_=gen;cursor_=0;
        }
        const auto quiesced=s.quiesced.load();const auto until=quiesced?std::min(now,quiesced):now;
        const auto begin=cursor_;
        while(cursor_<schedule_->config().jobs && schedule_->deadline(cursor_)<=until) {
            const auto finished=s.finished[cursor_].load(std::memory_order_acquire);
            if(finished)monitor_->finish(cursor_,finished);
            ++cursor_;
        }
        monitor_->poll(until);
        if(gen!=s.generation.load(std::memory_order_acquire))return 0;
        for(auto i=begin;i<cursor_;++i)if(const auto detected=monitor_->detected(i))s.detected[i]=detected;
        if(const auto fault=monitor_->first_fault()) {
            const auto epoch=s.epoch.load();
            if(!s.fault_ns.load()){s.fault_deadline=fault->deadline_ns;s.fault_ns=fault->detected_ns;}
            s.fault_epoch=epoch;return epoch;
        }
        return s.fault_epoch.load();
    }
};
class NativeExecutionWatch {
    NativeWatchChannel channel_;std::unique_ptr<M4ExecutionWatch> watch_;
    std::unique_ptr<RollingJobs> owner_jobs_,monitor_jobs_;bool exported_=false;std::thread monitor_thread_;
    std::filesystem::path spool_path_;
    std::atomic<bool> done_{false},ready_{false};std::atomic<int> setup_error_{0};
    std::function<void(std::uint32_t)> protect_;
    std::function<void()> monitor_checkpoint_;
    std::size_t owner_;std::uint64_t origin_,stop_;bool fifo_;
    struct WakeGap {
        std::uint64_t requested, actual, prior_start, prior_end, prior_cpu;
    };
    std::array<WakeGap,64> wake_gaps_{};
    std::size_t gap_count_=0;
    std::uint64_t owner_start_=0, owner_end_=0, owner_cpu_=0, maximum_lateness_=0;
    void write_wakes(const std::string& prefix) const {
        std::ofstream stream(prefix+".wake.csv");
        stream<<"requested,actual,prior_start,prior_end,prior_cpu\n";
        for(std::size_t i=0;i<std::min(gap_count_,wake_gaps_.size());++i) {
            const auto& g=wake_gaps_[i];
            stream<<g.requested<<','<<g.actual<<','<<g.prior_start<<','<<g.prior_end<<','<<g.prior_cpu<<'\n';
        }
        stream.close();
        if(!stream)throw std::runtime_error("write owner wake gaps");
    }

public:
    runtime_support::ThreadInfo monitor_info,owner_info;
    NativeExecutionWatch(const std::string& channel,std::size_t owner,std::uint64_t origin,std::uint64_t duration,bool fifo,std::function<void(std::uint32_t)> protect,std::function<void()> checkpoint={})
      :channel_(channel),protect_(std::move(protect)),monitor_checkpoint_(std::move(checkpoint)),owner_(owner),origin_(origin),stop_(origin+duration),fifo_(fifo) {
        if(streaming_watch()) {
            const auto path=std::filesystem::path(channel);
            spool_path_=path.parent_path().parent_path()/(path.filename().string()+"-"+std::to_string(origin));
            owner_jobs_=std::make_unique<RollingJobs>(spool_path_.string()+".owner",origin+100000000,stop_,owner);
            monitor_jobs_=std::make_unique<RollingJobs>(spool_path_.string()+".monitor",origin+100000000,stop_,9);
        } else watch_=std::make_unique<M4ExecutionWatch>(origin+100000000,stop_,(1U<<owner)|(1U<<9));
        auto& s=channel_.get();s.generation=0;s.enable=origin+100000000;s.stop=stop_;s.quiesced=0;s.epoch=0;s.fault_epoch=0;s.fault_ns=0;s.fault_deadline=0;
        if (auto* bounded = channel_.bounded()) {
            bounded->owner_progress.reset();
            bounded->monitor_progress.reset();
        }
        for(std::size_t i=0;i<kNativeWatchSlots;++i){s.finished[i]=0;s.detected[i]=0;}
        s.generation.store(origin,std::memory_order_release);
        monitor_thread_=std::thread([this]{
            try{configure_thread(0,fifo_?20:0);monitor_info.capture();}catch(const std::system_error& e){setup_error_=e.code().value();}catch(...){setup_error_=-1;}
            ready_.store(true,std::memory_order_release);
            if(setup_error_)return;
            auto* bounded = channel_.bounded();
            auto release=M4ReleaseGrid{origin_,2000000}.after(runtime_support::now_ns());
            while(!done_.load()) {
                runtime_support::sleep_until(release);if(done_)break;
                const auto start=runtime_support::now_ns();const auto cpu=m4_cpu();
                const auto job=watch_?watch_->begin_requested(9,start,true,release):monitor_jobs_->begin(start,release);
                if(monitor_checkpoint_)monitor_checkpoint_();
                if(watch_)for(const auto& fault:watch_->poll(9,runtime_support::now_ns()))if(fault) {
                    auto& s=channel_.get();const auto e=s.epoch.load();
                    if(!s.fault_ns.load()){s.fault_deadline=fault->timing.deadline_ns;s.fault_ns=fault->timing.detected_ns;}
                    s.fault_epoch=e;protect_(e);
                }
                if(owner_jobs_) {
                    const auto detected=runtime_support::now_ns();
                    // Keep strict per-slot evidence. In bounded mode the independent
                    // monitor watches completed control bodies across slot boundaries.
                    const auto deadline=bounded?0:owner_jobs_->miss(detected);
                    if (bounded) {
                        if (auto epoch = watch_continuity(*bounded, origin_, detected, false, channel_.owner_limit())) protect_(epoch);
                    }
                    if(deadline || !owner_jobs_->spool.ok() || !monitor_jobs_->spool.ok()){
                        auto& s=channel_.get();if(!s.fault_ns.load()){s.fault_deadline=deadline;s.fault_ns=detected;}
                        s.fault_epoch=s.epoch.load();protect_(s.fault_epoch.load());}
                }
                const auto end=runtime_support::now_ns();
                if(watch_)watch_->finish(9,job,end,m4_cpu()-cpu);
                else monitor_jobs_->finish(job,end,m4_cpu()-cpu);
                if(job)channel_.get().finished[*job%kNativeWatchSlots].store(end,std::memory_order_release);
                if (bounded && job) bounded->monitor_progress.finish(end, bounded->shared.enable.load(), monitor_continuity_ns);
                release=M4ReleaseGrid{origin_,2000000}.after(end);
            }
        });
        while(!ready_.load(std::memory_order_acquire))std::this_thread::yield();
        if(setup_error_){stop();throw std::system_error(setup_error_.load(),std::generic_category(),"native monitor setup");}
    }
    static void configure_thread(int cpu,int priority) {
        cpu_set_t mask;CPU_ZERO(&mask);CPU_SET(cpu,&mask);
        int e=pthread_setaffinity_np(pthread_self(),sizeof(mask),&mask);if(e)throw std::system_error(e,std::generic_category(),"native affinity");
        sched_param p{};p.sched_priority=priority;e=pthread_setschedparam(pthread_self(),priority?SCHED_FIFO:SCHED_OTHER,&p);if(e)throw std::system_error(e,std::generic_category(),"native policy");
        runtime_support::ThreadInfo actual;actual.capture();
        if(actual.policy!=(priority?SCHED_FIFO:SCHED_OTHER) || actual.priority!=priority || actual.allowed_cpus!=std::vector<int>{cpu})throw std::runtime_error("native setup readback mismatch");
    }
    static std::uint64_t m4_cpu(){timespec t{};clock_gettime(CLOCK_THREAD_CPUTIME_ID,&t);return std::uint64_t(t.tv_sec)*1000000000+t.tv_nsec;}
    std::uint64_t next_wake(std::uint64_t now, OwnerStartWindow window=OwnerStartWindow::Period)const {
        const auto poll=M4ReleaseGrid{origin_,200000}.after(now);
        return owner_jobs_?owner_jobs_->next_wake(now,poll,window):poll;
    }
    void epoch(std::uint32_t value){channel_.get().epoch=value;}
    bool faulted(){return channel_.get().fault_ns.load()!=0;}
    std::optional<std::size_t> begin(std::uint64_t requested){
        const auto actual=runtime_support::now_ns();
        if(watch_)return watch_->begin_requested(owner_,actual,true,requested);
        if(owner_end_ && actual>=requested && requested>=origin_ && requested<stop_) {
            maximum_lateness_=std::max(maximum_lateness_,actual-requested);
            if(actual-requested>=1000000 || owner_end_-owner_start_>=1000000) {
                if(gap_count_<wake_gaps_.size())
                    wake_gaps_[gap_count_]={requested,actual,owner_start_,owner_end_,owner_cpu_};
                ++gap_count_;
            }
        }
        owner_start_=actual;
        return owner_jobs_->begin(actual,requested);
    }
    void finish(std::optional<std::size_t> job,std::uint64_t cpu){
        const auto end=runtime_support::now_ns(),used=m4_cpu()-cpu;
        if(watch_)watch_->finish(owner_,job,end,used);
        else {
            owner_end_=end;
            owner_cpu_=used;
            owner_jobs_->finish(job,end,used);
            if (auto* bounded = channel_.bounded(); bounded && job)
                bounded->owner_progress.finish(end, bounded->shared.enable.load(), channel_.owner_limit());
        }
    }
    void stop(){if(!done_.exchange(true))channel_.get().quiesced=runtime_support::now_ns();if(monitor_thread_.joinable())monitor_thread_.join();}
    void write(const std::string& prefix) {
        stop();if(exported_)return;
        const auto* mode=std::getenv("STRATADRIVE_M13_HOST_AUDIT");
        const bool host_audit=owner_jobs_ && mode && std::string_view(mode)=="1";
        auto& s=channel_.get();
        if(owner_jobs_)write_wakes(prefix);
        if(host_audit){
            // Acknowledged file ranges may already have been reclaimed. The owner
            // and monitor keep their independent live state and only seal the spools here.
            static_assert(sizeof(M4ExecutionRow)==72,"Host Watchdog evidence ABI");
            if(!owner_jobs_->spool.finish() || !monitor_jobs_->spool.finish())
                throw std::runtime_error("rolling watchdog disk drain");
        } else {
            std::ofstream out(prefix+".watch.csv");out<<"owner,slot,release,deadline,start,end,cpu,detected,requested\n";
            if(owner_jobs_){owner_jobs_->export_rows(out,s.quiesced,s.fault_deadline,s.fault_ns);monitor_jobs_->export_rows(out,s.quiesced,s.fault_deadline,s.fault_ns);}
            if(watch_)for(auto r:watch_->rows()){if(r.owner==9)r.detected_ns=s.detected[r.slot].load();out<<r.owner<<','<<r.slot<<','<<r.release_ns<<','<<r.deadline_ns<<','<<r.start_ns<<','<<r.end_ns<<','<<r.cpu_ns<<','<<r.detected_ns<<','<<r.requested_wake_ns<<'\n';}
            out.close();if(!out)throw std::runtime_error("write native watchdog rows");
        }
        std::ofstream info(prefix+".watch.json");info<<"{\"origin\":"<<origin_<<",\"stop\":"<<stop_<<",\"quiesced\":"<<s.quiesced<<",\"fault_ns\":"<<s.fault_ns<<",\"fault_deadline\":"<<s.fault_deadline<<",\"fault_epoch\":"<<s.fault_epoch<<",\"owner_wake_gaps\":"<<gap_count_<<",\"max_owner_wake_lateness_ns\":"<<maximum_lateness_<<",\"monitor\":";monitor_info.write_json(info);info<<",\"owner\":";owner_info.write_json(info);
        if(host_audit)
            info<<",\"raw\":{\"file\":\""<<spool_path_.filename().string()<<"\",\"role\":"<<owner_
                <<",\"owner_rows\":"<<owner_jobs_->written<<",\"monitor_rows\":"<<monitor_jobs_->written<<'}';
        info<<"}\n";
        if (auto* bounded = channel_.bounded()) {
            std::ofstream policy(prefix + ".continuity.json");
            policy<<"{\"profile\":\"bounded-v1\",\"owner_limit_ns\":"<<channel_.owner_limit()
                  <<",\"monitor_limit_ns\":"<<monitor_continuity_ns
                  <<",\"owner_gap_deadline_ns\":"<<bounded->owner_progress.first_gap
                  <<",\"monitor_gap_deadline_ns\":"<<bounded->monitor_progress.first_gap<<"}\n";
            policy.close();
            if (!policy) throw std::runtime_error("write native continuity evidence");
        }
        info.close();if(!info)throw std::runtime_error("write native watchdog evidence");exported_=true;
    }
    ~NativeExecutionWatch(){stop();}
};
}
