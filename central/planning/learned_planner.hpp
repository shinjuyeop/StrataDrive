#pragma once

#include "plan_gate.hpp"

#include <chrono>
#include <filesystem>
#include <memory>

namespace stratadrive::central {

enum class LearnedStatus { Warmup, Input, Identity, Expired, Timeout, Unavailable, Shape, Numeric,
    Exception, GateRejected, Accepted, Sampled };
enum class LearnedSchedule { Original, InterleavedWall };
enum class LearnedTestFault { None, Timeout, Invalid };
enum class LearnedDecoder { Raw, ObstacleEnvelope, Following };

struct LearnedRow {
    std::array<float,10> ego{};
    std::array<float,32> route{};
    std::array<float,144> objects{};
    std::array<float,8> route_mask{},object_mask{},velocity_mask{};
    float history_mask=0;
};

struct LearnedTensor {
    static constexpr std::size_t size=12*(10+32+144+8+8+8+1);
    std::array<float,size> values{};
};

struct LearnedOutput {
    std::array<float,86> values{};
};

struct LearnedInference {
    LearnedStatus status=LearnedStatus::Unavailable;
    std::uint64_t wall_ns=0;
    LearnedOutput output{};
};

class LearnedModel {
public:
    explicit LearnedModel(const std::filesystem::path& manifest);
    ~LearnedModel();
    std::uint32_t revision() const noexcept;
    LearnedDecoder decoder() const noexcept;
    LearnedInference infer(const LearnedTensor&) noexcept;
private:
    struct State;
    std::unique_ptr<State> state_;
};

LearnedRow pack_learned_row(const PlanningInput&,const PlanningRoute&,const MetricWorldModel&,
    const LocalizationImu&);
LearnedTensor stack_learned_rows(const std::array<LearnedRow,12>&);

struct LearnedWorkerTiming {
    std::uint64_t started_ns,finished_ns,cpu_ns,voluntary_switches,involuntary_switches;
    std::optional<std::uint64_t> runqueue_ns;
};

struct LearnedAudit {
    LearnedStatus status=LearnedStatus::Warmup;
    PlanReason gate_reason=PlanReason::None;
    std::uint64_t sequence=0,release_ns=0,scheduled_ns=0,admission_ns=0,expires_ns=0,wall_ns=0;
    std::optional<PlanCandidate> candidate;
    std::optional<LearnedOutput> raw;
    std::optional<LearnedRow> row;
    std::optional<double> retained_velocity;
    struct Following {
        double pace_mps,stopping_limit_mps;
        double neutral_v1_mps,neutral_v2_mps,neutral_goal_x_m,neutral_goal_y_m;
    };
    std::optional<Following> following;
    std::optional<std::uint64_t> following_wall_ns;
    std::optional<std::uint64_t> skipped_submit_ns;
    std::optional<std::uint64_t> submitted_ns;
    std::optional<LearnedWorkerTiming> worker_timing;
};

struct LearnedCompletion {
    std::uint64_t sequence,wall_ns,enqueue_to_finish_ns;
    LearnedStatus inference_status;
    std::optional<LearnedWorkerTiming> worker_timing;
};

class LearnedShadow {
public:
    LearnedShadow(const std::filesystem::path& manifest,const PlanningRoute&,const MetricWorldModel&,
        std::chrono::nanoseconds simulation_wait=std::chrono::milliseconds(10),
        LearnedSchedule schedule=LearnedSchedule::Original);
    ~LearnedShadow();
    bool wait_until_loaded(std::chrono::milliseconds timeout);
    void release(std::uint64_t now,const LocalizationSnapshot*,const MetricScene*,
        const LocalizationSnapshot* capture,const AvailableForce*,const LocalizationImu*,
        LearnedTestFault=LearnedTestFault::None,std::uint64_t prior_offer_expiry_ns=0,
        bool history_only=false);
    void admit(std::uint64_t now,const LocalizationSnapshot* current,const MetricScene* scene,
        const AvailableForce* force,bool profile_following=false);
    const std::optional<LearnedAudit>& audit() const noexcept;
    const std::optional<ValidatedPlan>& approved() const noexcept;
    const std::optional<LearnedCompletion>& discarded_completion() const noexcept;
private:
    struct State;
    std::unique_ptr<State> state_;
};

} // namespace stratadrive::central
