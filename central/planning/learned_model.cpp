#include "learned_planner.hpp"

#include <algorithm>
#include <charconv>
#include <chrono>
#include <cmath>
#include <fstream>
#include <iomanip>
#include <openssl/evp.h>
#include <onnxruntime_cxx_api.h>
#include <sstream>
#include <stdexcept>

namespace stratadrive::central {
namespace {
using Shape=std::vector<int64_t>;
const std::array<const char*,7> input_names{"ego","route","objects","history_mask","route_mask","object_mask","velocity_mask"};
const std::array<const char*,3> output_names{"trajectory","target_speed","risk"};
const std::array<Shape,7> input_shapes{Shape{1,12,10},{1,12,8,4},{1,12,8,18},{1,12},{1,12,8},{1,12,8},{1,12,8}};
const std::array<Shape,3> output_shapes{Shape{1,21,4},{1,1},{1,1}};
constexpr std::array<std::size_t,7> input_sizes{120,384,1728,12,96,96,96};

std::string sha256(const std::vector<char>& bytes) {
    std::array<unsigned char,EVP_MAX_MD_SIZE> digest{};
    unsigned size=0;
    if(EVP_Digest(bytes.data(),bytes.size(),digest.data(),&size,EVP_sha256(),nullptr)!=1)
        throw std::runtime_error("learned SHA-256");
    std::ostringstream hex;
    for(unsigned i=0;i<size;++i)hex<<std::hex<<std::setfill('0')<<std::setw(2)<<unsigned(digest[i]);
    return hex.str();
}

std::vector<char> model_bytes(const std::filesystem::path& manifest,std::uint32_t& revision,LearnedDecoder& decoder) {
    std::ifstream input(manifest);
    std::string version,revision_text,digest,name,extra;
    if(!(input>>version>>revision_text>>digest>>name) || input>>extra ||
       (version!="M11_LEARNED_V1" && version!="M11_LEARNED_V2" && version!="M11_LEARNED_V3") ||
       digest.size()!=64 || name!="planner.onnx")
        throw std::runtime_error("learned model manifest format");
    const auto end=revision_text.data()+revision_text.size();
    const auto parsed=std::from_chars(revision_text.data(),end,revision);
    if(parsed.ec!=std::errc{} || parsed.ptr!=end || !revision)
        throw std::runtime_error("learned model revision");
    if(version=="M11_LEARNED_V2")decoder=LearnedDecoder::ObstacleEnvelope;
    if(version=="M11_LEARNED_V3")decoder=LearnedDecoder::Following;
    const auto path=manifest.parent_path()/name;
    const auto file_size=std::filesystem::file_size(path);
    if(file_size==0 || file_size>8*1024*1024)throw std::runtime_error("learned model size");
    std::vector<char> bytes(file_size);
    std::ifstream file(path,std::ios::binary);
    if(!file.read(bytes.data(),static_cast<std::streamsize>(bytes.size())) || file.peek()!=EOF ||
       sha256(bytes)!=digest)throw std::runtime_error("learned model SHA-256 mismatch");
    return bytes;
}

bool masks_valid(const LearnedTensor& input) {
    const auto& a=input.values;
    constexpr std::size_t history=120+384+1728,route=history+12,objects=route+96,velocity=objects+96;
    for(std::size_t i=history;i<a.size();++i)if(a[i]!=0 && a[i]!=1)return false;
    for(std::size_t i=0;i<96;++i) {
        if(a[route+i]>a[history+i/8] || a[objects+i]>a[history+i/8] || a[velocity+i]>a[objects+i])
            return false;
    }
    return true;
}

bool input_range(const LearnedTensor& input) {
    constexpr std::array<double,10> limit{2.21,30,5,1,1,2,100000,100000,20000,20000};
    for(std::size_t row=0;row<12;++row)for(std::size_t col=0;col<limit.size();++col)
        if(std::abs(input.values[row*10+col])>limit[col])return false;
    for(std::size_t i=120;i<120+384+1728;++i)if(std::abs(input.values[i])>100)return false;
    return true;
}

bool output_range(const LearnedOutput& output) {
    const auto& v=output.values;
    for(std::size_t i=0;i<84;i+=4)
        if(v[i]<-.01 || v[i]>4.2 || std::abs(v[i+1])>1.5 || std::abs(v[i+2])>.5 || v[i+3]<0 || v[i+3]>2)
            return false;
    return v[84]>=0 && v[84]<=2 && v[85]>=0 && v[85]<=1;
}
}

struct LearnedModel::State {
    std::uint32_t revision=0;
    LearnedDecoder decoder=LearnedDecoder::Raw;
    Ort::Env env{ORT_LOGGING_LEVEL_WARNING,"stratadrive-learned"};
    Ort::Session session{nullptr};
    Ort::MemoryInfo cpu=Ort::MemoryInfo::CreateCpu(OrtArenaAllocator,OrtMemTypeDefault);
    explicit State(const std::filesystem::path& manifest) {
        if(std::string(Ort::GetVersionString())!="1.23.2")throw std::runtime_error("learned ORT version");
        const auto bytes=model_bytes(manifest,revision,decoder);
        Ort::SessionOptions options;
        options.SetIntraOpNumThreads(1).SetInterOpNumThreads(1).SetExecutionMode(ORT_SEQUENTIAL)
            .SetGraphOptimizationLevel(ORT_ENABLE_EXTENDED);
        session=Ort::Session(env,bytes.data(),bytes.size(),options);
        if(session.GetInputCount()!=input_names.size() || session.GetOutputCount()!=output_names.size())
            throw std::runtime_error("learned model tensor count");
        Ort::AllocatorWithDefaultOptions allocation;
        for(std::size_t i=0;i<input_names.size();++i) {
            const auto type=session.GetInputTypeInfo(i);
            const auto info=type.GetTensorTypeAndShapeInfo();
            if(std::string(session.GetInputNameAllocated(i,allocation).get())!=input_names[i] ||
               info.GetElementType()!=ONNX_TENSOR_ELEMENT_DATA_TYPE_FLOAT || info.GetShape()!=input_shapes[i])
                throw std::runtime_error("learned input tensor contract");
        }
        for(std::size_t i=0;i<output_names.size();++i) {
            const auto type=session.GetOutputTypeInfo(i);
            const auto info=type.GetTensorTypeAndShapeInfo();
            if(std::string(session.GetOutputNameAllocated(i,allocation).get())!=output_names[i] ||
               info.GetElementType()!=ONNX_TENSOR_ELEMENT_DATA_TYPE_FLOAT || info.GetShape()!=output_shapes[i])
                throw std::runtime_error("learned output tensor contract");
        }
    }
};

LearnedModel::LearnedModel(const std::filesystem::path& path):state_(std::make_unique<State>(path)) {}
LearnedModel::~LearnedModel()=default;
std::uint32_t LearnedModel::revision() const noexcept {return state_->revision;}
LearnedDecoder LearnedModel::decoder() const noexcept {return state_->decoder;}

LearnedInference LearnedModel::infer(const LearnedTensor& input) noexcept {
    LearnedInference result;
    if(!std::all_of(input.values.begin(),input.values.end(),[](float v){return std::isfinite(v);}) ||
       !input_range(input)) {
        result.status=LearnedStatus::Numeric;return result;
    }
    if(!masks_valid(input)) {result.status=LearnedStatus::Shape;return result;}
    const auto start=std::chrono::steady_clock::now();
    try {
        auto copy=input.values;
        std::array<Ort::Value,7> values{Ort::Value{nullptr},Ort::Value{nullptr},Ort::Value{nullptr},
            Ort::Value{nullptr},Ort::Value{nullptr},Ort::Value{nullptr},Ort::Value{nullptr}};
        std::size_t offset=0;
        for(std::size_t i=0;i<values.size();++i) {
            const auto& shape=input_shapes[i];
            values[i]=Ort::Value::CreateTensor<float>(state_->cpu,copy.data()+offset,input_sizes[i],shape.data(),shape.size());
            offset+=input_sizes[i];
        }
        const auto outputs=state_->session.Run(Ort::RunOptions{nullptr},input_names.data(),values.data(),values.size(),
            output_names.data(),output_names.size());
        offset=0;
        for(std::size_t i=0;i<outputs.size();++i) {
            const auto info=outputs[i].GetTensorTypeAndShapeInfo();
            if(info.GetShape()!=output_shapes[i] || info.GetElementType()!=ONNX_TENSOR_ELEMENT_DATA_TYPE_FLOAT) {
                result.status=LearnedStatus::Shape;return result;
            }
            const auto count=info.GetElementCount();
            std::copy_n(outputs[i].GetTensorData<float>(),count,result.output.values.begin()+offset);
            offset+=count;
        }
        result.status=std::all_of(result.output.values.begin(),result.output.values.end(),
            [](float v){return std::isfinite(v);}) && output_range(result.output)?LearnedStatus::Accepted:LearnedStatus::Numeric;
    } catch(const std::exception&) {
        result.status=LearnedStatus::Exception;
    }
    result.wall_ns=std::chrono::duration_cast<std::chrono::nanoseconds>(std::chrono::steady_clock::now()-start).count();
    return result;
}
} // namespace stratadrive::central
