#pragma once
#include "transport_trace.hpp"
#include "../../../interfaces/common/async_evidence.hpp"
#include <filesystem>
#include <fstream>
#include <vector>
namespace stratadrive::someip::test {
struct Trace final : transport::TransportTrace {
    std::ofstream out;
    std::vector<transport::TransportTraceRow> rows;
    bool overflow = false;
    std::unique_ptr<runtime::AsyncEvidence<transport::TransportTraceRow,2048>> stream;
    void format(const transport::TransportTraceRow& r) {
        out << r.stage << ',' << r.time_ns << ',' << r.peer << ',' << r.epoch << ',' << r.token << ','
            << r.sent_ns << ',' << r.deadline_ns << ',' << r.operation << ',' << r.outcome << ','
            << r.result_source_ns << ',' << r.original_source_ns << ',' << r.inner_deadline_ns << ','
            << r.payload_source_ns << '\n';
    }
    Trace(const std::filesystem::path &path, std::size_t capacity) : out(path) {
        out<<"event,ns,peer,epoch,token,sent,deadline,operation,decision,source,original_source,inner_deadline,payload_source\n";
        if(std::getenv("STRATADRIVE_CARLA_STREAM"))
            stream=std::make_unique<runtime::AsyncEvidence<transport::TransportTraceRow,2048>>([this](const auto& r){format(r);});
        else rows.reserve(capacity);
    }
    bool drain() {
        if(stream && !stream->finish())overflow=true;
        for(const auto& r:rows)format(r);
        rows.clear();out.flush();return !overflow && bool(out);
    }
    ~Trace(){drain();}
    void record(transport::TransportTraceRow r) noexcept override {
        if(stream){if(!stream->append(r))overflow=true;return;}
        if (rows.size() < rows.capacity())
            rows.push_back(r);
        else
            overflow = true;
    }
};
} // namespace stratadrive::someip::test
