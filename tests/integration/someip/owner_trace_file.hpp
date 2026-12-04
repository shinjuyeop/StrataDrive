#pragma once
#include "transport_trace.hpp"
#include <filesystem>
#include <fstream>
#include <vector>
namespace stratadrive::someip::test {
struct Trace final : transport::TransportTrace {
    std::ofstream out;
    std::vector<transport::TransportTraceRow> rows;
    bool overflow = false;
    Trace(const std::filesystem::path &path, std::size_t capacity) : out(path) { rows.reserve(capacity); }
    ~Trace() {
        out << "event,ns,peer,epoch,token,sent,deadline,operation,decision,source,original_source,inner_"
               "deadline,payload_source\n";
        for (const auto &r : rows)
            out << r.stage << ',' << r.time_ns << ',' << r.peer << ',' << r.epoch << ',' << r.token << ','
                << r.sent_ns << ',' << r.deadline_ns << ',' << r.operation << ',' << r.outcome << ','
                << r.result_source_ns << ',' << r.original_source_ns << ',' << r.inner_deadline_ns << ','
                << r.payload_source_ns << '\n';
    }
    void record(transport::TransportTraceRow r) noexcept override {
        if (rows.size() < rows.capacity())
            rows.push_back(r);
        else
            overflow = true;
    }
};
} // namespace stratadrive::someip::test
