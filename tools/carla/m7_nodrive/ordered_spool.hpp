#pragma once
#include <algorithm>
#include <array>
#include <cstring>
#include <vector>
#include <atomic>
#include <cerrno>
#include <chrono>
#include <cstdint>
#include <fcntl.h>
#include <pthread.h>
#include <sched.h>
#include <string>
#include <thread>
#include <unistd.h>

namespace stratadrive { namespace evidence {
// Single producer. The worker owns both append positions. A published index
// points only to a complete record. Capture fails closed on lag, full disk or IO error.
class OrderedSpool {
    static constexpr unsigned capacity=256;
    std::array<std::string,capacity> slots_;
    const std::size_t fixed_size_;
    std::vector<char> fixed_rows_;
    int data_=-1,index_=-1;
    std::atomic<std::uint64_t> head_{0},tail_{0};
    std::atomic<bool> closing_{false},failed_{false};
    std::thread writer_;
    struct Entry {std::uint64_t offset,size;};
    static bool write_all(int fd,const void* p,std::size_t n) {
        auto bytes=static_cast<const char*>(p);
        while(n) {
            const auto count=::write(fd,bytes,n);
            if(count<0 && errno==EINTR)continue;
            if(count<=0)return false;
            bytes+=count;n-=std::size_t(count);
        }
        return true;
    }
    static bool read_all(int fd,void* p,std::size_t n,std::uint64_t at) {
        auto bytes=static_cast<char*>(p);
        while(n) {
            const auto count=::pread(fd,bytes,n,at);
            if(count<0 && errno==EINTR)continue;
            if(count<=0)return false;
            bytes+=count;n-=std::size_t(count);at+=std::size_t(count);
        }
        return true;
    }
    void run() {
        sched_param policy{};
        if(pthread_setschedparam(pthread_self(),SCHED_OTHER,&policy)) {failed_=true;return;}
        std::uint64_t read=0,offset=0;
        for(;;) {
            const bool close=closing_.load();
            const auto available=head_.load(std::memory_order_acquire);
            while(read<available) {
                if(fixed_size_) {
                    const auto first=read%capacity;
                    const auto count=std::min<std::uint64_t>(available-read,capacity-first);
                    std::array<Entry,capacity> index;
                    for(std::size_t i=0;i<count;++i)index[i]={offset+i*fixed_size_,fixed_size_};
                    if(!write_all(data_,fixed_rows_.data()+first*fixed_size_,count*fixed_size_) ||
                       !write_all(index_,index.data(),count*sizeof(Entry))) { failed_=true;return; }
                    offset+=count*fixed_size_;
                    read+=count;
                    tail_.store(read,std::memory_order_release);
                    continue;
                }
                const auto& row=slots_[read%capacity];
                const Entry e{offset,row.size()};
                if(!write_all(data_,row.data(),row.size()) || !write_all(index_,&e,sizeof e)) {
                    failed_=true;return;
                }
                offset+=row.size();
                tail_.store(++read,std::memory_order_release);
            }
            if(close)break;
            std::this_thread::sleep_for(std::chrono::milliseconds(1));
        }
        if(fdatasync(data_) || fdatasync(index_))failed_=true;
    }
public:
    explicit OrderedSpool(const std::string& path,mode_t permissions=0600,std::size_t fixed_size=0)
      :fixed_size_(fixed_size),fixed_rows_(capacity*fixed_size) {
        constexpr int mode=O_RDWR|O_CREAT|O_EXCL|O_NOFOLLOW|O_CLOEXEC;
        data_=open(path.c_str(),mode,permissions);
        if(data_>=0)index_=open((path+".idx").c_str(),mode,permissions);
        if(data_<0 || index_<0)failed_=true;
        else writer_=std::thread(&OrderedSpool::run,this);
    }
    bool ok() const {return !failed_.load();}
    bool append(const void* p,std::size_t size) {
        const auto write=head_.load(std::memory_order_relaxed);
        if(!ok() || closing_ || !size || size>1048576 || (fixed_size_ && size!=fixed_size_) || write-tail_.load(std::memory_order_acquire)>=capacity) {
            failed_=true;return false;
        }
        if(fixed_size_)std::memcpy(fixed_rows_.data()+(write%capacity)*fixed_size_,p,size);
        else slots_[write%capacity].assign(static_cast<const char*>(p),size);
        head_.store(write+1,std::memory_order_release);return true;
    }
    bool read(std::uint64_t slot,std::string& value) const {
        Entry e{};
        if(slot>=tail_.load(std::memory_order_acquire) || !read_all(index_,&e,sizeof e,slot*sizeof e) ||
           !e.size || e.size>1048576)return false;
        value.resize(e.size);
        return read_all(data_,&value[0],value.size(),e.offset);
    }
    bool finish() {
        closing_=true;
        if(writer_.joinable())writer_.join();
        return ok() && head_==tail_.load();
    }
    ~OrderedSpool(){finish();if(data_>=0)close(data_);if(index_>=0)close(index_);}
};
}}
