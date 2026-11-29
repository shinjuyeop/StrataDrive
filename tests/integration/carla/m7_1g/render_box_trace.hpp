#pragma once
#include <algorithm>
#include <array>
#include <cmath>
#include <cstring>
#include "perception_2k_ipc.hpp"
#include <cerrno>
#include <charconv>
#include <cstdint>
#include <fstream>
#include <iomanip>
#include <stdexcept>
#include <string>
#include <sys/socket.h>
#include <unistd.h>
#include <vector>

// One nonblocking observation at the existing native perception poll. No
// packet or field from this descriptor is an input to ECU state or control.
class RenderBoxTrace {
    static constexpr std::size_t capacity = 512;
    struct Row {
        std::uint64_t poll, received, source_received;
        std::size_t size;
        const char* outcome;
        std::array<unsigned char, 4608> bytes;
    };
    int fd_ = -1;
    std::vector<Row> rows_;
    std::size_t used_ = 0;
    bool failed_ = false;
    std::array<unsigned char,140> identity_{};
    std::uint64_t last_frame_ = 0;

    // The source endpoint is inherited by the native owner only. Retain a
    // bounded history because the box for frame N can follow the next export.
    struct Source {
        std::array<unsigned char,84> bytes{};
        std::uint64_t received = 0;
    };
    std::array<Source,16> sources_{};
    std::size_t cursor_ = 0;
    int source_fd_ = -1;
    bool source_closed_ = false;
    std::uint64_t last_source_frame_ = 0;

    template<class Clock> void read_source(Clock now) {
        if (source_fd_ < 0 || source_closed_) return;
        Source source;
        const auto n = recv(source_fd_,source.bytes.data(),source.bytes.size(),MSG_DONTWAIT | MSG_TRUNC);
        if (n < 0 && (errno == EAGAIN || errno == EWOULDBLOCK || errno == EINTR)) return;
        if (n == 0) {source_closed_ = true; return;}
        std::uint64_t frame, begin, end;
        std::memcpy(&frame,source.bytes.data()+20,8);
        std::memcpy(&begin,source.bytes.data()+36,8);
        std::memcpy(&end,source.bytes.data()+44,8);
        source.received = now();
        if (n != static_cast<ssize_t>(source.bytes.size()) ||
            std::memcmp(source.bytes.data(),"PSW1",4) ||
            std::memcmp(source.bytes.data()+4,identity_.data()+4,16) ||
            frame <= last_source_frame_ || !begin || begin > end || end > source.received) {
            source_closed_ = true;
            failed_ = true;
            return;
        }
        last_source_frame_ = frame;
        sources_[cursor_] = source;
        cursor_ = (cursor_ + 1) % sources_.size();
    }
    std::uint64_t matched_source(const Row& row) const {
        if (source_closed_ || row.size < 238) return 0;
        for (const auto& source : sources_) {
            const auto* witness = source.bytes.data();
            if (source.received && !std::memcmp(witness+20,row.bytes.data()+172,16) &&
                !std::memcmp(witness+36,row.bytes.data()+204,16) &&
                !std::memcmp(witness+52,row.bytes.data()+100,32)) return source.received;
        }
        return 0;
    }

    // RBX1 is little endian. Read unaligned packed fields via memcpy.
    template<class T> static T field(const Row& row, std::size_t offset) {
        static_assert(__BYTE_ORDER__ == __ORDER_LITTLE_ENDIAN__, "RBX1 Host trace byte order");
        T value;
        std::memcpy(&value, row.bytes.data()+offset, sizeof(value));
        return value;
    }
    const char* classify(const Row& row, const stratadrive::central::PerceptionIpcView& state) {
        constexpr std::size_t header = 238, box = 41;
        constexpr std::uint64_t lifetime = 100000000;
        if (row.size < header || std::memcmp(row.bytes.data(), identity_.data(), 100) ||
            std::memcmp(row.bytes.data()+132, identity_.data()+100, 40)) return "session_or_header";
        const auto count = field<std::uint16_t>(row,236);
        if (count>100 || row.size!=header+count*box) return "packet_size";
        for (std::size_t i=0;i<count;++i) {
            const auto pos=header+i*box;
            const auto label=row.bytes[pos];
            const auto score=field<double>(row,pos+1);
            const auto x=field<double>(row,pos+9), y=field<double>(row,pos+17);
            const auto r=field<double>(row,pos+25), b=field<double>(row,pos+33);
            if (!(label==0 || label==1 || label==2 || label==3 || label==5 || label==7) ||
                !(score>=0 && score<=1) || !std::isfinite(x) || !std::isfinite(y) ||
                !std::isfinite(r) || !std::isfinite(b) || x>=r || y>=b) return "box_fields";
        }
        const auto physical=field<std::uint64_t>(row,172), source=field<std::uint64_t>(row,180);
        const auto frame=field<std::uint64_t>(row,188), renderer_source=field<std::uint64_t>(row,196);
        const auto acquired=field<std::uint64_t>(row,204), end=field<std::uint64_t>(row,212);
        const auto callback=field<std::uint64_t>(row,220), boxes=field<std::uint64_t>(row,228), now=row.received;
        if (!physical || !source || !renderer_source || !acquired || frame<=last_frame_ ||
            acquired>end || end>callback || callback>boxes || boxes>now) return "frame_or_clock";
        last_frame_=frame;
        if (!state.initialized || state.state_fault || state.disconnected) return "native_session_unavailable";
        if (!state.wall_enable_ns || state.wall_enable_ns>state.state_received_wall_ns ||
            state.state_received_wall_ns>now) return "state_wall_clock";
        if (now-state.state_received_wall_ns>=lifetime) return "stale_native_state";
        if (source<state.source_enable_ns || acquired<state.wall_enable_ns) return "before_enable";
        if (source>state.state_source_ns || physical>state.state_frame) return "future_physical_state";
        if (now-acquired>=lifetime) return "scene_wall_expired";
        if (state.state_source_ns-source>=lifetime) return "physical_source_expired";
        if (now-callback>=lifetime) return "callback_expired";
        return "time_eligible";
    }

public:
    explicit RenderBoxTrace(const char* descriptor, const char* source_descriptor = nullptr) {
        if (source_descriptor && !descriptor) throw std::runtime_error("source requires render trace");
        if (!descriptor) return;
        const std::string text(descriptor);
        const auto split=text.find(':');
        if (split==std::string::npos || text.size()-split-1!=identity_.size()*2)
            throw std::runtime_error("render box trace session length");
        for (std::size_t i=0; i<identity_.size(); ++i) {
            const char* first=text.data()+split+1+i*2;
            const auto decoded=std::from_chars(first,first+2,identity_[i],16);
            if (decoded.ec!=std::errc() || decoded.ptr!=first+2)
                throw std::runtime_error("render box trace session encoding");
        }
        const auto parsed = std::from_chars(text.data(), text.data()+split, fd_);
        int type = 0;
        socklen_t length = sizeof(type);
        if (parsed.ec != std::errc() || parsed.ptr != text.data()+split || fd_ < 0 ||
            getsockopt(fd_, SOL_SOCKET, SO_TYPE, &type, &length) || type != SOCK_SEQPACKET)
            throw std::runtime_error("render box trace descriptor");
        if (source_descriptor) {
            const std::string source(source_descriptor);
            const auto parsed_source = std::from_chars(source.data(),source.data()+source.size(),source_fd_);
            if (parsed_source.ec != std::errc() || parsed_source.ptr != source.data()+source.size() ||
                source_fd_ < 0 || source_fd_ == fd_ ||
                getsockopt(source_fd_,SOL_SOCKET,SO_TYPE,&type,&length) || type != SOCK_SEQPACKET)
                throw std::runtime_error("physical source descriptor");
        }
        rows_.resize(capacity + 1);
    }
    ~RenderBoxTrace() { if (fd_ >= 0) close(fd_); if (source_fd_ >= 0) close(source_fd_); }

    template<class Clock> void observe(const stratadrive::central::PerceptionIpcView& state, Clock now) {
        if (fd_ < 0 || failed_) return;
        read_source(now);
        auto& row = rows_[used_];
        const auto n = recv(fd_, row.bytes.data(), row.bytes.size(), MSG_DONTWAIT | MSG_TRUNC);
        if (n < 0 && (errno == EAGAIN || errno == EWOULDBLOCK || errno == EINTR)) return;
        if (n == 0) return;
        if (n < 0 || static_cast<std::size_t>(n) > row.bytes.size() || used_ == capacity) {
            failed_ = true;
            return;
        }
        row.received = now();
        row.poll = state.observed_wall_ns;
        row.size = static_cast<std::size_t>(n);
        row.source_received = matched_source(row);
        row.outcome = classify(row, state);
        if (source_fd_ >= 0 && !row.source_received && std::strcmp(row.outcome,"time_eligible")==0)
            row.outcome = "physical_source_unverified";
        ++used_;
    }
    void write(const std::string& prefix) const {
        if (fd_ < 0) return;
        std::ofstream out(prefix + "-render-boxes.jsonl");
        for (std::size_t i=0; i<used_; ++i) {
            const auto& row = rows_[i];
            out << "{\"poll_ns\":" << std::dec << row.poll << ",\"received_ns\":" << row.received;
            if (source_fd_ >= 0) out << ",\"source_received_ns\":" << row.source_received;
            out << ",\"outcome\":\"" << row.outcome << "\""
                << ",\"packet_hex\":\"" << std::hex << std::setfill('0');
            for (std::size_t j=0; j<row.size; ++j) out << std::setw(2) << unsigned(row.bytes[j]);
            out << "\"}\n";
        }
        out.close();
        if (!out || failed_) throw std::runtime_error("incomplete separate-world box trace");
    }
};
