# Physics and camera rendering separation

One physical owner supplies authoritative state; a separate world renders camera
images from bounded completed snapshots. The explicit500us native service trial
passed30s and300s, including exact original replay, all raw hashes and eight frozen
supplemental audits. It preserved sequential Front ACK→Rear delivery and original
expiry. An opt-in 2K/10Hz pedestrian trial connects a corroborated exposure to the normal stop input.
Continuous availability and general scene admission remain open.

Current settings and results are maintained in
[project status](../project-status.md#최신-m10-판단) and the
[explicit 500us service candidate](../test-plan/evidence/m10_service_half_v1/README.md).
Earlier normal/failed experiments and the DXC lifecycle fix are indexed in
[Host execution history](../archive/implementation-history.md#m10-host-실행-이력).
The contractual ownership and timestamp rules below apply to every configuration.

## Optional state-path diagnostics

`--profile-state-path` requires the existing bounded30/300s endurance mode.
The owner preallocates fixed-size monotonic/thread-CPU records for admission,
staging, pre/post physics, original acquisition, solver-work formatting and
publication. Native records each existing service call and the exact consumed
frame/acquisition source. No shared-memory ABI, control deadline or source clock
changes. Records are serialized after physical execution; `state_path` is a
sibling of the immutable original receipt, so cached scene queries remain equal.

The diagnostic join checks HV against the original work end, acquisition,
oldest actuator and coil source. HV input time is not necessarily a physical
acquisition timestamp. The unchanged physical/joint audits remain authoritative.
The read-only50ms host sampler reports sequential frequency/thermal brackets,
unavailable counters and its own CPU cost. Wall minus thread CPU includes
waiting, preemption, parallel physics work and measurement skew; it is not a
kernel scheduling trace. Diagnostic integrity alone does not establish stability.

`--structured-state` is a separate opt-in bounded-endurance candidate. Physics
and solver-work objects bypass internal serialization/parsing; canonical bounded
internal admission requests enter the same authentication/admission logic.
External RPC parser/size checks remain unchanged, and oversized or noncanonical
internal envelopes use the original text path. Before native START, the client
requires actual UE bit-exact number/state and envelope checks. Original numeric
computation, source fields, cached receipts and protection remain unchanged.
Finite object values use the direct path; NaN/Infinity use the original writer/
parser so the optimization does not bypass its rejection. Nested nonfinite
fixtures and finite pointer identity are checked before START as well.
The first live attempt stopped during INIT with a native monitor scheduling
fault; its moving comparison is unavailable and the candidate is not promoted.

## Chosen ownership boundary

Keep one authoritative physical world and the existing native ECU/Actual/solver
settlement owner. Camera rendering runs in a separate process/world that
consumes immutable completed physical snapshots. A render stall must not require
the authoritative owner to wait for rendering, camera readback, inference or IPC.

```mermaid
flowchart LR
    ECU[Native ECU and original protection] -->|Actual and original authority| P[Authoritative physical owner]
    P -->|Completed solver receipts| ECU
    P -->|Bounded immutable scene snapshots| R[Separate camera rendering process]
    R -->|Original image and scene provenance| I[Prepared inference worker]
    I -.->|Typed control mapping pending| S[Existing shadow receiver]
```

The physical owner remains the only source of solver work, sensor feedback and
energy settlement. The rendering world never supplies vehicle physics, ECU input
freshness, command authority or a replacement world clock. Re-entering world physics
from `FFrameEndSync`'s event-wait loop is outside this design: the game-thread and
scene ownership rules still apply. Removing the fence, extending input deadlines,
or moving only Python inference does not establish this boundary.

## Scene provenance and admission contract

- Export only completed snapshots with session/epoch, authoritative frame and
  logical time, original physical acquisition wall bracket, map/configuration
  identity and a complete set of relevant actor poses/dynamic scene state. Missing
  actors, incompatible geometry/weather, gaps or discontinuities must be explicit.
  An ego-only moving camera is insufficient for dynamic scene fidelity.
- Use a finite nonblocking producer channel, one immutable in-use snapshot and at
  most one pending latest snapshot. Replacement/drop is recorded. The renderer
  acknowledges no control credit. Rendering overload must not grow owner queues.
- The rendered image must retain both its actual renderer frame/time and the exact
  authoritative snapshot used for the scene. Scene acquisition age, render timing
  and callback receipt are different facts. A late callback cannot refresh scene
  age, and a renderer frame must not be relabelled as an authoritative CARLA frame.
- Define and test the new typed provenance-to-receiver mapping before enabling
  acceptance. The current same-world frame contract cannot silently ingest a second
  world's images. Preserve exclusive source/receipt100ms checks and actual-state
  wall-age<100ms; add a scene-age rejection where the old contract cannot express
  render queue delay. No cross-clock subtraction or timestamp extrapolation.
- Rendering pause, process exit, queue overflow, clock/session mismatch and
  out-of-order output must produce unavailable shadow data. Existing vehicle
  watchdogs, freshness, NoDrive, recovery and INIT authority remain unchanged.

## Ordered implementation checks

1. The explicit5ms physical owner and trusted5ms/10ms observer are implemented.
   Native ECU periods and 2/4ms deadlines stay fixed. Default HV30ms remains;
   bounded HV50 trials explicitly select existing ADR-0066 with source30ms.
   The optional 500us service cadence changes communication polling, not ECU releases.
2. `physical_ai/perception/scene_mailbox_v1.py` implements one in-flight and one
   pending latest snapshot, trusted inventory/configuration, original acquisition
   age, disconnect/expiry rejection and acknowledgements with no control credit.
   Three actor-root transforms and the camera calibration are joined to original
   receipts in the live paired path. The wheel-enabled 30s run also matched the
   four original ego wheel animation offsets to all 278 mapped images.
   In the first sampled 30s run, all 15 exposures checked for bones, material
   slots and lamp state exceeded 100ms. A second run retained the original
   three-actor observations in the owner until after STOP. The live receipt
   carried their frame, ticket, capture times and record index. Five of 17
   checked exposures had final boxes within 100ms. Two were still eligible
   at a recorded native read assuming immediate delivery. Actual publications
   and acceptances were zero. Admission also requires verified scene evidence
   at decision time and the [typed provenance boundary](perception-render-provenance-v1.md).
   [Original sample](../test-plan/evidence/m10_visual_samples_v1/live/visual.json) ·
   [Deferred sample records](../test-plan/evidence/m10_visual_samples_v1/deferred/visual.json)
   [Live wheel evidence](../test-plan/evidence/m10_wall_wheels_v1/irq-placement-v2/wheels.json)
3. Finite normal concurrency and actual renderer stop/death have separate retained
   tests. The selected30s configuration uses a20Hz scene-query cap, a20Hz renderer
   progression cap and a100ms model camera period (target10Hz). These are distinct
   rates and do not change physical5ms or relabel source timestamps. Live raw BGRA
   is written to NVMe; lossless archive compression runs after control finishes.
4. Preserve every actual frame and failed verdict. Latest physical outcomes,
   root-cause evidence, restoration and exact replay are indexed in
   [project status](../project-status.md#최신-m10-판단). Closed raw shards can opt in
   to bounded sync/cache hints; original bytes and image hashes remain mandatory.
   Temporary NVMe asset placement retains original asset inodes and restores them.
   The stock-renderer comparison is not adopted because measured scene age is
   about 496ms median. The completed source-editor/500us service trial preserves
   sequential acknowledgements and original expiry checks. Preparation or replay
   success is not live physical acceptance. Camera 20Hz is not an acceptance gate;
   retain 1× wall behavior without silently slowing simulation.
5. With the source witness enabled, the native receiver matches each detection
   to the physical observer's exported scene digest, frame and acquisition time.
   The optional visual witness compares sampled actor state from both worlds.
   The receiver checks the matching evidence and original exclusive 100ms
   deadlines again at actual 20ms controller releases. The moving source-loss
   trial connects loss of the witness channel to native protection.
   [Native releases and source-loss response](../test-plan/evidence/m10_source_witness_v1/README.md)

6. `--pedestrian-stop`은 주행 중 실제 제어 주기에 같은 노출의 원본·시각 증명과
   보행자 박스의 유효성을 확인하고 정상 정지 요청을 보낸다. 원본 물리 시각이나
   wall 시각에서 기한이 만료되면 해당 권한을 종료한다. `--wall-rejoin`에서는
   같은 차량의 네 바퀴 정지, 토크, 접촉기와 전원을 확인한 후 새 전역 INIT를
   시작한다. 새 세션의 주행에는 새 운행 허가가 필요하다. 이전 세션의 보호
   신호는 래치 상태로 보존한다. [실제 수용과 재가입 시험](../test-plan/evidence/m10_witnessed_stop_v1/README.md)

This is Host SIL work. Independent model quality, metric world modeling and each
Jetson Thor/Orin NX deployment remain separate. The transport boundary permits
later board-specific adapters; remote clock synchronization and board optimization
have not been validated.

## 연속 정지 Host SIL 프로파일

`--continuous-stop`은 30초 2K·10Hz, MaxFPS 120, 두 장면 증명과 동일 차량 재가입이 있는 구성에서 선택한다. 원본 장면과 native 상태, 실제 제어 시각을 비교한다. 각 요청에는 epoch, 물리·렌더 프레임, 원본 취득·source 시각, 별도 제어 요청 순번·발행·만료 시각이 남는다. 재초기화 시 원래 세션의 정지 의도와 장면을 폐기한다. 정상 정지 완료 판정은 정지 요청 수용, 정상 제동 Actual, 실제 정차와 HV-off를 요구한다. [시간 계약](../requirements/timing-requirements.md#m10-2k10hz-host-sil-연속-정지) · [검증 결과](../test-plan/evidence/m10_stop_closeout_v1/README.md)
