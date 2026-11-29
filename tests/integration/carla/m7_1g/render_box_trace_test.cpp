#include "render_box_trace.hpp"
#include <gtest/gtest.h>
#include <filesystem>

namespace {
template<class T, std::size_t N>
void put(std::array<unsigned char,N>& bytes, std::size_t offset, T value) {
    std::memcpy(bytes.data()+offset,&value,sizeof(value));
}

TEST(RenderBoxTrace, ReceivesOnlyBoundSessionAndPreservesExclusiveDeadline) {
    std::array<unsigned char,238> bytes{};
    std::memcpy(bytes.data(),"RBX1",4);
    for (std::size_t i=0;i<5;++i) put(bytes,132+i*8,std::uint64_t{i+1});
    const std::array<std::uint64_t,8> clocks{71,80,7,10,40,60,72,90};
    for (std::size_t i=0;i<clocks.size();++i) put(bytes,172+i*8,clocks[i]);
    std::ostringstream identity;
    identity<<std::hex<<std::setfill('0');
    for (std::size_t i=0;i<172;++i)
        if (i<100 || i>=132) identity<<std::setw(2)<<unsigned(bytes[i]);
    int fds[2];
    ASSERT_EQ(socketpair(AF_UNIX,SOCK_SEQPACKET,0,fds),0);
    RenderBoxTrace receiver((std::to_string(fds[0])+":"+identity.str()).c_str());
    stratadrive::central::PerceptionIpcView state;
    state.initialized=true; state.wall_enable_ns=1; state.state_received_wall_ns=100;
    state.source_enable_ns=1; state.state_source_ns=80; state.state_frame=71;
    auto deliver=[&](std::uint64_t now){
        ASSERT_EQ(send(fds[1],bytes.data(),bytes.size(),0),static_cast<ssize_t>(bytes.size()));
        state.observed_wall_ns=now;
        receiver.observe(state,[now]{return now;});
    };
    receiver.observe(state,[]{return 99;}); // Empty nonblocking read.
    deliver(101);
    deliver(102);
    bytes[36]^=1;deliver(103);bytes[36]^=1; // Unregistered calibration.
    put(bytes,188,std::uint64_t{8});
    state.state_received_wall_ns=100000020;
    deliver(100000039); // 99,999,999 ns old.
    put(bytes,188,std::uint64_t{9});
    deliver(100000040);
    close(fds[1]);
    char dir[]="/tmp/stratadrive-box-test-XXXXXX";
    ASSERT_NE(mkdtemp(dir),nullptr);
    const std::string prefix=std::string(dir)+"/native";
    receiver.write(prefix);
    std::ifstream in(prefix+"-render-boxes.jsonl");
    for (const std::string outcome:{"time_eligible","frame_or_clock","session_or_header","time_eligible","scene_wall_expired"}) {
        std::string line;
        EXPECT_TRUE(static_cast<bool>(std::getline(in,line)));
        EXPECT_NE(line.find("\"outcome\":\""+outcome+"\""),std::string::npos);
    }
    EXPECT_EQ(in.peek(),EOF);
    std::filesystem::remove_all(dir);
}
}
