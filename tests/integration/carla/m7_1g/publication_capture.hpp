#pragma once
#include "async_evidence.hpp"
#include <algorithm>
#include <array>
#include <chrono>
#include <filesystem>
#include <fstream>
#include <stdexcept>
#include <string>

namespace stratadrive::m12 {
// Single producer after the actual shared-slot publish. Only this timing export is optional.
class PublicationCapture {
    using Row = std::array<std::uint64_t, 5>;
    const std::string mode_, path_;
    std::ofstream csv_;
    std::unique_ptr<runtime::AsyncEvidence<Row>> queue_;
    std::uint64_t eligible_{}, written_{}, max_pickup_{}, max_write_{};
    bool unavailable_{};
    static std::uint64_t steady_ns() {
        using namespace std::chrono;
        return duration_cast<nanoseconds>(steady_clock::now().time_since_epoch()).count();
    }
public:
    PublicationCapture(const std::string& prefix, const std::string& mode, bool streaming)
        : mode_(mode), path_(prefix + "-publication.csv") {
        if(mode!="audit" && mode!="runtime" && mode!="debug")throw std::invalid_argument("unknown recording profile");
        if(!streaming || mode=="runtime")return;
        try {
            csv_.exceptions(std::ios::failbit | std::ios::badbit);
            csv_.open(path_);
            csv_ << "sequence,observed_nx,received_host,publish_begin_host,publish_end_host\n";
            queue_=std::make_unique<runtime::AsyncEvidence<Row>>([this](const Row& r){
                const auto begin=steady_ns();
                csv_<<r[0]<<','<<r[1]<<','<<r[2]<<','<<r[3]<<','<<r[4]<<'\n';
                max_pickup_=std::max(max_pickup_,begin-r[4]);
                max_write_=std::max(max_write_,steady_ns()-begin);
                ++written_;
            });
        } catch(const std::ios_base::failure&) {
            if(mode_=="audit")throw;
            unavailable_=true;
        }
    }
    bool timing() const {return queue_ && !unavailable_;}
    void observe(const Row& r) {
        ++eligible_;
        if(timing() && !queue_->append(r)) {
            unavailable_=true;
            if(mode_=="audit")throw std::runtime_error("proof publication writer full");
        }
    }
    void finish(const std::string& prefix) {
        if(queue_ && !queue_->finish())unavailable_=true;
        try {if(csv_.is_open())csv_.close();}
        catch(const std::ios_base::failure&) {unavailable_=true;}
        std::ofstream status;
        status.exceptions(std::ios::badbit | std::ios::failbit);
        status.open(prefix+"-recording.json");
        status<<"{\"profile\":\""<<mode_<<"\",\"publication_eligible\":"<<eligible_
              <<",\"publication_formatted\":"<<written_<<",\"publication_omitted\":"<<eligible_-written_
              <<",\"writer_failed\":"<<(unavailable_?"true":"false")
              <<",\"publication_highwater\":"<<(queue_?queue_->peak():0)
              <<",\"max_pickup_ns\":"<<max_pickup_<<",\"max_format_ns\":"<<max_write_<<"}\n";
        status.close();
        if(unavailable_ && mode_=="audit")throw std::runtime_error("proof publication stream drain");
    }
};
}
