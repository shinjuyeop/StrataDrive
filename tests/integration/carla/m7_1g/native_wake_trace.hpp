#pragma once

#include "watch_timing.hpp"
#include <array>
#include <cerrno>
#include <cstdint>
#include <fstream>
#include <stdexcept>
#include <string>
#include <sys/mman.h>
#include <unistd.h>
#include <vector>

namespace stratadrive::m7_functional {

// Reserve() alone leaves anonymous pages to be faulted in on the release path.
// Populate only this process's existing trace mappings before the first release.
template<class Row>
int populate_trace(const std::vector<Row>& rows) {
    if (!rows.capacity()) return 0;
#ifdef MADV_POPULATE_WRITE
    const long page = sysconf(_SC_PAGESIZE);
    if (page <= 0) return EINVAL;
    const auto start = reinterpret_cast<std::uintptr_t>(rows.data());
    const auto base = start - start % static_cast<unsigned long>(page);
    const auto bytes = rows.capacity() * sizeof(Row);
    return madvise(reinterpret_cast<void*>(base), bytes + (start - base), MADV_POPULATE_WRITE) == 0 ? 0 : errno;
#else
    return ENOTSUP;
#endif
}

struct NativeWakeSample {
    std::uint64_t due{},previous_publish{},previous_cpu{},before_sleep{},after_sleep{},read_begin{};
    WatchThreadStamp before,after;
};

class NativeWakeTrace {
public:
    explicit NativeWakeTrace(bool enabled) {
        if (enabled) samples_.reserve(1024);
    }
    int populate() const { return populate_trace(samples_); }
    void observe(const NativeWakeSample& sample, std::uint64_t period) {
        ++calls_;
        if (!(sample.before.error || sample.after.error) && sample.read_begin >= sample.due &&
            sample.read_begin - sample.due < period) return;
        ++delayed_or_error_;
        if (samples_.size() < samples_.capacity()) samples_.push_back(sample);
    }
    void write(const std::string& prefix, const std::array<int,4>& page_errors) const {
        std::ofstream csv(prefix+"-wake.csv");
        csv << "due_ns,previous_publish_ns,previous_cpu_ns,before_sleep_ns,after_sleep_ns,read_begin_ns,"
               "before_cpu_ns,after_cpu_ns,before_cpu,after_cpu,before_minor,after_minor,"
               "before_voluntary,after_voluntary,before_involuntary,after_involuntary,before_error,after_error\n";
        for (const auto& s : samples_) {
            const auto& a=s.before; const auto& b=s.after;
            csv << s.due << ',' << s.previous_publish << ',' << s.previous_cpu << ',' << s.before_sleep << ','
                << s.after_sleep << ',' << s.read_begin << ',' << a.cpu_ns << ',' << b.cpu_ns << ','
                << a.cpu << ',' << b.cpu << ',' << a.minor_faults << ',' << b.minor_faults << ','
                << a.voluntary << ',' << b.voluntary << ',' << a.involuntary << ',' << b.involuntary << ','
                << a.error << ',' << b.error << '\n';
        }
        std::ofstream summary(prefix+"-wake.json");
        summary << "{\"calls\":" << calls_ << ",\"delayed_or_error\":" << delayed_or_error_
                << ",\"recorded\":" << samples_.size() << ",\"populate_errno\":["
                << page_errors[0] << ',' << page_errors[1] << ',' << page_errors[2] << ',' << page_errors[3] << "]}\n";
        if (!csv || !summary) throw std::runtime_error("native wake trace write");
    }
private:
    std::vector<NativeWakeSample> samples_;
    std::uint64_t calls_{},delayed_or_error_{};
};
}
