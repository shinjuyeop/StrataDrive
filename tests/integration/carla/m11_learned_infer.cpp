#include "learned_planner.hpp"

#include <fstream>
#include <iostream>
#include <stdexcept>

using namespace stratadrive::central;

int main(int argc,char** argv) {
    try {
        if(argc!=4)throw std::runtime_error("learned inference MANIFEST INPUT_F32 OUTPUT_STATUS_NS_F32");
        LearnedModel model(argv[1]);
        std::ifstream in(argv[2],std::ios::binary);
        std::ofstream out(argv[3],std::ios::binary);
        if(!in || !out)throw std::runtime_error("learned parity file");
        LearnedTensor input;
        while(in.peek()!=EOF) {
            if(!in.read(reinterpret_cast<char*>(input.values.data()),sizeof(input.values)))
                throw std::runtime_error("bad input shape or truncated row");
            const auto result=model.infer(input);
            const auto status=static_cast<std::uint32_t>(result.status);
            out.write(reinterpret_cast<const char*>(&status),sizeof(status));
            out.write(reinterpret_cast<const char*>(&result.wall_ns),sizeof(result.wall_ns));
            out.write(reinterpret_cast<const char*>(result.output.values.data()),sizeof(result.output.values));
        }
        if(!out)throw std::runtime_error("learned parity write");
        return 0;
    } catch(const std::exception& e) {
        std::cerr<<e.what()<<'\n';return 1;
    }
}
