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

TEST(RenderBoxTrace, RequiresOriginalFrameClocksAndDigestFromIndependentSource) {
    std::array<unsigned char,238> box{};
    std::memcpy(box.data(),"RBX1",4);
    std::array<unsigned char,84> source{};
    std::memcpy(source.data(),"PSW1",4);
    const std::array<std::uint64_t,4> physical{71,80,40,60};
    for (std::size_t i=0; i<physical.size(); ++i) put(source,20+i*8,physical[i]);
    std::memcpy(box.data()+172,source.data()+20,16);
    std::memcpy(box.data()+204,source.data()+36,16);
    put(box,196,std::uint64_t{10});
    put(box,220,std::uint64_t{72});
    put(box,228,std::uint64_t{90});
    int boxes[2], witnesses[2];
    ASSERT_EQ(socketpair(AF_UNIX,SOCK_SEQPACKET,0,boxes),0);
    ASSERT_EQ(socketpair(AF_UNIX,SOCK_SEQPACKET,0,witnesses),0);
    const std::string descriptor=std::to_string(boxes[0])+":52425831"+std::string(272,'0');
    RenderBoxTrace receiver(descriptor.c_str(),std::to_string(witnesses[0]).c_str(),true);
    stratadrive::central::PerceptionIpcView state;
    state.initialized=true; state.wall_enable_ns=1; state.state_received_wall_ns=100;
    state.source_enable_ns=1; state.state_source_ns=90; state.state_frame=80;
    std::uint64_t frame=0;
    auto deliver=[&] {
        put(box,188,++frame);
        state.observed_wall_ns=100+frame;
        ASSERT_EQ(send(boxes[1],box.data(),box.size(),0),static_cast<ssize_t>(box.size()));
        receiver.observe(state,[&]{return state.observed_wall_ns;});
    };
    deliver(); // No independent source.
    ASSERT_EQ(send(witnesses[1],source.data(),source.size(),0),static_cast<ssize_t>(source.size()));
    deliver(); // Exact original is now available.
    for (const auto offset : {100,172,180,204,212}) {
        box[offset] ^= 1;
        deliver();
        box[offset] ^= 1;
    }
    // Same source, two renderer exposures. Visual proof designates only one.
    auto visual=source;
    std::memcpy(visual.data(),"VSW1",4);
    put(visual,28,frame+1);
    put(visual,36,std::uint64_t{10});
    put(visual,44,std::uint64_t{100});
    ASSERT_EQ(send(witnesses[1],visual.data(),visual.size(),0),static_cast<ssize_t>(visual.size()));
    deliver();
    receiver.release(1,108,109,true,&state);
    state.state_received_wall_ns=100000020;
    state.observed_wall_ns=100000020;
    receiver.release(2,100000038,100000039,true,&state);
    receiver.release(3,100000039,100000040,true,&state);
    state.state_received_wall_ns=100;
    deliver();
    EXPECT_EQ(receiver.source_fault_ns(),0U);
    close(witnesses[1]);
    deliver(); // Even a matching old record cannot survive a source disconnect.
    EXPECT_EQ(receiver.source_fault_ns(),state.observed_wall_ns);
    close(boxes[1]);
    char dir[]="/tmp/stratadrive-witness-test-XXXXXX";
    ASSERT_NE(mkdtemp(dir),nullptr);
    const auto prefix=std::string(dir)+"/native";
    receiver.write(prefix);
    std::ifstream in(prefix+"-render-boxes.jsonl");
    std::ifstream releases(prefix+"-render-releases.csv");
    std::string line;
    ASSERT_TRUE(static_cast<bool>(std::getline(releases,line))); // header
    for (const std::string expected : {"time_eligible","time_eligible","scene_wall_expired"}) {
        ASSERT_TRUE(static_cast<bool>(std::getline(releases,line)));
        EXPECT_EQ(line.substr(line.rfind(',')+1),expected);
    }
    for (unsigned i=0;i<10;++i) {
        std::string line;
        ASSERT_TRUE(static_cast<bool>(std::getline(in,line)));
        const auto visual_field = i==7 ? "\"visual_received_ns\":108," : "\"visual_received_ns\":0,";
        EXPECT_NE(line.find(visual_field),std::string::npos);
        const auto expected=(i==1 || i==7 || i==8) ? "time_eligible" : "physical_source_unverified";
        EXPECT_NE(line.find(std::string("\"outcome\":\"")+expected+"\""),std::string::npos);
    }
    EXPECT_EQ(in.peek(),EOF);
    std::filesystem::remove_all(dir);
}

TEST(RenderBoxTrace, StopRequiresTheSameWitnessedPersonAndOriginalExclusiveDeadline) {
    for (bool continuous : {false,true}) {
        int boxes[2], witnesses[2];
        ASSERT_EQ(socketpair(AF_UNIX,SOCK_SEQPACKET,0,boxes),0);
        ASSERT_EQ(socketpair(AF_UNIX,SOCK_SEQPACKET,0,witnesses),0);
        std::array<unsigned char,279> box{};
        std::memcpy(box.data(),"RBX1",4);
        const std::array<std::uint64_t,8> fields{71,80,7,10,40,60,72,90};
        for (std::size_t i=0;i<fields.size();++i) put(box,172+8*i,fields[i]);
        put(box,236,std::uint16_t{1});
        put(box,239,.9);put(box,263,3.0);put(box,271,10.0);
        std::array<unsigned char,84> witness{};
        std::memcpy(witness.data(),"PSW1",4);
        std::memcpy(witness.data()+20,box.data()+172,16);
        std::memcpy(witness.data()+36,box.data()+204,16);
        const auto descriptor=std::to_string(boxes[0])+":52425831"+std::string(272,'0');
        RenderBoxTrace receiver(descriptor.c_str(),std::to_string(witnesses[0]).c_str(),true,continuous);
        stratadrive::central::PerceptionIpcView state;
        state.initialized=true;state.wall_enable_ns=1;state.state_received_wall_ns=99;
        state.source_enable_ns=1;state.state_source_ns=90;state.state_frame=80;state.observed_wall_ns=100;
        ASSERT_EQ(send(witnesses[1],witness.data(),84,0),84);
        ASSERT_EQ(send(boxes[1],box.data(),box.size(),0),279);
        receiver.observe(state,[]{return 100;});
        EXPECT_FALSE(receiver.pedestrian(state,101));
        std::memcpy(witness.data(),"VSW1",4);put(witness,28,std::uint64_t{7});
        put(witness,36,std::uint64_t{10});put(witness,44,std::uint64_t{101});
        ASSERT_EQ(send(witnesses[1],witness.data(),84,0),84);
        state.observed_wall_ns=102;
        receiver.observe(state,[]{return 102;});
        state.transport_fault=stratadrive::central::PerceptionIpcFault::TransportAge; // historical counter
        const auto input=receiver.pedestrian(state,100000039);
        ASSERT_TRUE(input);
        EXPECT_EQ(input->renderer_frame,7U);
        EXPECT_EQ(input->deadline(),continuous ? 200000040U : 100000040U);
        state.state_received_wall_ns=100000020;
        if(continuous) {
            EXPECT_TRUE(receiver.pedestrian(state,200000019));
            EXPECT_FALSE(receiver.pedestrian(state,200000020)); // native state age remains exclusive 100 ms
            state.state_received_wall_ns=199000000;
            EXPECT_TRUE(receiver.pedestrian(state,200000039));
            EXPECT_FALSE(receiver.pedestrian(state,200000040));
        }
        state.state_received_wall_ns=99;
        EXPECT_EQ(bool(receiver.pedestrian(state,100000040)),continuous);
        state.state_fault=true;
        EXPECT_FALSE(receiver.pedestrian(state,103));
        close(boxes[1]);close(witnesses[1]);
    }
}

TEST(RenderBoxTrace, OnlyNewOriginalObservationsCanReplaceStopEvidence) {
    using stratadrive::m7_functional::WitnessedPedestrian;
    WitnessedPedestrian previous{42,30,16,100,700,710,720,true,200000000};
    WitnessedPedestrian current{42,32,18,150,750,760,770,false,200000000};
    EXPECT_TRUE(current.follows(previous)); // a corroborated empty scene sustains an existing intent
    auto duplicate=previous;
    duplicate.state_received_ns=current.state_received_ns;
    EXPECT_FALSE(duplicate.follows(previous));
    EXPECT_EQ(duplicate.deadline(),previous.deadline());
    for(auto field:{&WitnessedPedestrian::physical_frame,&WitnessedPedestrian::renderer_frame,
                    &WitnessedPedestrian::source_ns,&WitnessedPedestrian::acquired_ns}) {
        auto replay=current;
        replay.*field=previous.*field;
        EXPECT_FALSE(replay.follows(previous));
    }
    current.epoch=41;
    EXPECT_FALSE(current.follows(previous));
}

}
