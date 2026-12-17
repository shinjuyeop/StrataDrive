# M11 주행 판단과 계획 아키텍처

M11-0 설계 기준은 M10을 종료한 `4fcc86e2`다. 적용 대상은 Host CARLA의 제한된
simulation-time 기능 시험이다. 구현과 수용은 M11-1~5에서 진행한다. 설계 수치는 시험
가설이며 실측값이나 실차 기준으로 사용하지 않는다. [M10 기능 근거](../test-plan/evidence/m10_simulation_stop_v1/README.md) · [ADR-0129](../archive/design-decisions.md#adr-0129) · [M11 검증 계획](../test-plan/m11-functional-protocol.md)

## 기준 코드와 배치

| 영역 | 현재 구현과 M11 연결 |
| --- | --- |
| M7 plant·센서 | 동기 10ms world tick, solver wheel/work, 단일 NoDrive actuation 및 EV 정산을 재사용한다. 시험 실행기는 `m7_1o_run.py` → `m7_1q_probe.py` → `m7_wheel_shadow`다. 기존 `POSE`의 ActorSnapshot 경로는 M8 fixture와 독립 평가에 사용한다. GNSS/IMU 및 depth 입구는 M11 프로파일에 추가한다. [Plant 계약](../interfaces/carla-plant-adapter.md) · [센서·wheel 전달 코드](../../tests/integration/carla/m7_1q_probe.py) |
| M10 검출·추적 | 등록된 D-FINE-M 960 CUDA 및 2560×1536 RGB, `Native2kReceiver`의 same-epoch 원천 검증과 class/IoU 기반 관측 tracking을 재사용한다. 2D 관측 history는 track당 최대 10건이다. native tracking을 연동 기준으로 삼고 Python tracker는 기존 오프라인 도구에 둔다. 현재 보행자 정지 fixture는 class 0의 검출을 쓰며 M11 거리 및 속도는 별도 입력에서 계산한다. [영상 연결](../../tests/integration/carla/m10_simulation_camera.py) · [native receiver](../../central/perception/perception_2k_receiver.cpp) · [Python tracker](../../physical_ai/perception/tracking.py) |
| `central/vehicle_state` · `central/world_model` | M11-1의 Localization과 pose history는 `central/vehicle_state`가 소유한다. `central/world_model`은 RGB+Depth metric fusion과 객체·전방 통로 관측을 제공한다. 센서 수신 adapter는 CARLA 시험 경계에 둔다. |
| `central/planning` | Classical Planner와 ONNX Runtime Learned 어댑터가 같은 인과적 입력으로 후보를 만든다. 기존 `SpeedSupervisor`와 `SupervisedSpeedRequest`는 별도 속도 전용 프로파일과 M8 force governor에서 사용한다. [Classical 계약](../interfaces/classical-planner.md) · [Learned 계약](../interfaces/learned-planner.md) · [기존 속도 계약](../interfaces/supervised-speed-proposal.md) |
| `central/safety` | `PlanGate`와 `PlanSupervisor`가 독립 검증, 최신 조건 검사 및 권한 전환을 담당한다. `ValidatedPlan`과 거절 사유는 `plan_gate.hpp`에 있다. [Supervisor](../../central/safety/plan_supervisor.cpp) · [게이트](../../central/safety/plan_gate.hpp) |
| Classical Controller | `central/lateral`의 Pure Pursuit와 `central/longitudinal`의 SpeedPI, wheel 입력, 포화 feedback/anti-windup을 재사용한다. 가용력 추정·목표 제한에 `AvailableForceEstimator`와 `AvailableForceReference`를 사용한다. [횡제어](../interfaces/lateral-route-controller.md) · [가용력과 PI 연결](../interfaces/supervised-speed-proposal.md#가용력-governor) |
| Central VCU·안전·진단 | `VehicleCoordinator`/ControlAllocation이 기존 `VehicleRequest`를 받아 자원과 권한을 확인하고 배분한다. VehicleManagement, RunLease, 8-role INIT, CAN/P05, NormalStop, 로컬 timeout/watchdog 및 Actual 증거를 재사용한다. 상위 첫 거절과 전환 이유는 기존 Fault Event/epoch 기록에 연결한다. [Coordinator](../../central/coordinator/vehicle_coordinator.cpp) · [배분](../../central/control_allocation/control_allocation.cpp) · [진단 계약](../interfaces/diagnostics.md) |
| `physical_ai/learned_planner` | feature 재생성, 학습·평가·export를 담당하고 Learned manifest와 실행 프로파일을 사용한다. [M11-4 모델과 봉인](../test-plan/evidence/m11_learned_v1/README.md) |

`SYS-AI-001`과 `TBD-10`의 M11 기능 범위에 4204 선행차 추종을 포함했다.
[F04 근거](../test-plan/evidence/m11_following_v1/README.md) · [요구사항](../requirements/system-requirements.md#normative-requirements) · [추적성](../test-plan/requirements-traceability.md)

## 데이터 흐름과 소유권

```mermaid
flowchart LR
    sim["CARLA · sensor / wheel feedback"] --> loc["Localization"]
    sim --> per["RGB detection / 2D tracks"]
    sim --> depth["Depth"]
    loc --> wm["Metric World Model"]
    per --> wm
    depth --> wm
    route["고정 경로 · 가용력"] --> cls["Classical Planner"]
    route --> learned["Temporal Learned Planner"]
    loc --> cls
    loc --> learned
    wm --> cls
    wm --> learned
    wm --> safe["Safety Supervisor"]
    loc --> safe
    route --> safe
    cls --> safe
    learned --> safe
    safe -->|validated plan| ctrl["Classical Controller"]
    ctrl --> vcu["Central VCU / ControlAllocation"]
    safe -->|protection request| vcu
    vcu --> ecus["Zone / Leaf ECU"]
    ecus -->|validated Actual| plant["단일 Plant Adapter"]
    plant --> sim
```

경로는 map hash·route revision에 묶인 rear-axle centerline과 구간별 속도/폭 프로파일이다.
ActorSnapshot·GT 객체/속도·센서의 실제 world transform은 별도 평가 채널에 기록한다. 온라인
기하에는 지도, 센서 측정, 고정 장착 보정과 추정 pose를 사용한다. 모델은 값 tensor를 출력하고,
신뢰된 adapter가 identity·source·deadline을 붙인다. Safety Supervisor가 발행하는
`ValidatedPlan`을 Classical Controller가 읽는다. 운행 권한은 기존 세션과 VCU의 소유다.

공통 frame은 오른손 project world의 `(CARLA x, -CARLA y, CARLA z)`와 left-positive yaw다.
Ego frame의 원점은 rear axle이며 x 전방, y 좌측, z 상방이다. 길이 m, 각도 rad,
속도 m/s, 가속도 m/s², 가용력 N을 사용한다. 고정 크기 in-process typed 계약으로 시작한다.
필수 입력마다 epoch, clock instance, source ID, sequence/frame, acquisition ns,
exclusive expiry ns와 valid/reason을 보존한다. 다중 입력은 각각 lineage를 갖는다.
산출 시각·수신 시각은 별도 필드이며 관측 시각을 바꾸지 않는다.

| 타입 및 소유자 | 핵심 필드와 유효성 |
| --- | --- |
| `LocalizationState` · `vehicle_state` | `estimate_ns, x_m, y_m, yaw_rad, v_mps, yaw_rate_rad_s, covariance[5,5]`, `Initializing / Valid / Degraded / Unavailable`, GNSS fix·IMU·wheel 각 원천과 보정 revision. 카메라 촬영 frame으로 pose history를 조회하고, Controller에는 신규 원천이 진행한 최신 유효 `RoutePose`를 제공한다. |
| `MetricScene` · `world_model` | `scene_sequence, capture_frame, reference_ns, expires_ns`, RGB/depth/fusion pose 및 route/calibration revision, `Observed / Incomplete / Unavailable`과 범위/사유. 각 `MetricTrack`은 epoch 내 `track_id, class_id, detection_confidence`, project-world `position_xy_m, velocity_xy_mps`, reference ego에서의 상대 위치/속도, inflation용 footprint 및 위치/속도 표준편차, 관측 lineage, `PositionOnly / PositionVelocity / Unavailable`을 담는다. 무검출은 별도 상태로 기록하고 센서 누락이나 데이터 거절과 구별한다. |
| `PlanCandidate` · 각 Planner | `Classical / Learned`, plan sequence, planner release, pose anchor 및 scene/route/feature revision, model revision(learned), source별 lineage, expiry·status, `trajectory[21]`, `target_speed_mps, risk`. 점은 anchor ego frame의 `x_m,y_m,yaw_rad,v_mps`, 0~2.0s(0.1s 간격)다. 타깃은 0.2s 지점 속도이며 model output과 궤적 값의 허용 차이는 0.05m/s다. |
| `ValidatedPlan` · `safety` | 선택한 후보, 선택 시각/모드/거절 사유, 경로와 속도 제한, clearance/가용력 검증값, 원래 expiry와 source별 provenance. Controller 입력 전용이며 `VehicleRequest`, steering angle, torque, pressure, permission 필드를 두지 않는다. |

## Localization

M11-1의 구현 타입과 원천별 검사는 [위치 추정 계약](../interfaces/localization.md)에 있다.

초기 구현은 rear-axle 2D EKF다. 상태는 `[x, y, ψ, v, b_g]`이며 gyro z에서 bias를 빼
yaw를 적분한다. 전방 IMU 가속으로 v를 예측하고 bicycle의 평면 운동식으로 위치를 전파한다.
후륜 wheel/Actual의 속도 관측은 양 후륜의 solver ω 기반 기존 경로와 검증된 wheel radius를
사용하며, GNSS update는 안테나 lever arm을 포함하는 위치 measurement model을 사용한다.
차량은 기존 MKZ/NoDrive geometry를 적용한다. IMU는 축 정렬 강체 장착이며 각속도 축 부호와
전방 가속의 정지·가속·좌우 회전 부호를 시험한다. 첫 범위는 평면에 가까운 고정 경로다.
IMU 경사/중력 투영과 wheel slip은 process/measurement noise 및 innovation으로 다루고
바이어스·경사 한계를 넘으면 추정을 거절한다.

GNSS의 위·경도는 같은 OpenDRIVE 지도와 CARLA 0.9.16의 `Map.geolocation_to_transform`에서
수평 좌표로 변환한 뒤 project 부호를 적용한다. 고도는 기록한다. 지도의 georeference가 없거나
revision이 다르면 startup을 차단한다. [SDK 좌표 변환 확인](../test-plan/m11-functional-protocol.md#m11-0-사전-확인)
[CARLA 0.9.16 센서](https://carla.readthedocs.io/en/0.9.16/ref_sensors/) · [GNSS producer](https://github.com/carla-simulator/carla/blob/0.9.16/Unreal/CarlaUE4/Plugins/Carla/Source/Carla/Sensor/GnssSensor.cpp) · [좌표 변환 구현](https://github.com/carla-simulator/carla/blob/0.9.16/LibCarla/source/carla/geom/GeoLocation.cpp) · [IMU producer](https://github.com/carla-simulator/carla/blob/0.9.16/Unreal/CarlaUE4/Plugins/Carla/Source/Carla/Sensor/InertialMeasurementUnit.cpp)

INIT에서 정지 wheel·신선한 IMU와 고유 GNSS fix 10개를 모아 평균 좌표와 정지 gyro bias를
초기화한다. 초기 yaw는 지정 start segment의 지도 접선으로 둔다. fixture의 spawn heading
오차는 ±2° 이내로 사전 등록하고 측정값은 평가에 기록한다. 움직인 뒤 wheel·gyro 예측과
GNSS 위치 변화로 yaw를 갱신한다. IMU compass는 기록에서만 사용한다. IMU/wheel 연속성과
GNSS innovation gate(2D NIS ≤9.21), covariance 및 결과 범위를 같이 확인한다. 초기 Valid
기준은 위치 주축 표준편차 ≤0.30m, yaw 표준편차 ≤3°, |gyro bias|≤0.02rad/s다.
초기 수음은 기존 non-driving INIT 경계에서 수행한다. GNSS age≥150ms면 `Degraded`로
전환해 진단용 추정을 250ms 미만까지 기록할 수 있다. Controller에는 Valid만 전달한다.
IMU 또는 wheel이 만료되거나 clock/epoch·유한성 조건이 깨지면 `Unavailable`을 전파한다.
보호가 걸린 뒤 구동 재개에는 기존 새 INIT가 필요하다. SLAM과 신규 지도 생성은 M11 밖이다.

## Metric World Model

M11-2의 실제 평면 시험에서 광축 거리 방식을 확인했다. 구현 타입, 출처 및 통로 지원의
[현재 계약](../interfaces/metric-world-model.md)과 [실행 판정](../test-plan/evidence/m11_metric_world_v1/README.md)을 따른다.

| 거리 후보 | 검토 |
| --- | --- |
| CARLA depth camera | 동일 시뮬레이션 장면에서 정렬된 metric 관측을 얻을 수 있어 초기 기준으로 채택한다. 별도 카메라·동기화·투영 검증이 필요하다. CARLA depth는 시뮬레이션 센서이며 실차 및 RGB-only 배포에서는 동등한 관측을 제공할 센서 또는 검증된 거리 추정 경로가 필요하다. |
| 단안 지면 투영 | 추가 센서가 적다. 거리 오차가 camera pitch·경사·가림 및 box의 접지점 위치에 민감하다. 짧은 거리의 접지 객체 후보에 적합하며 초기 기준에 섞지 않는다. |
| RGB depth 모델 | 이미지 한 장으로 확장할 수 있으나 절대 scale, 교정, CARLA→실영상 차이와 추가 모델 검증이 필요하다. 별도 후속 후보로 둔다. |

기존 RGB에 동일 intrinsics·강체 장착 자세·노출 주기의 depth camera를 붙인다.
episode/ego/sensor pair·원래 frame·ns·calibration을 일치시킨다. 원본 BGRA의
`1000 × (R + 256G + 65536B) / 16777215`를 m 단위로 해석한다. 중심과 가장자리의
알려진 평면으로 axial depth 계측인지 ray range인지 M11-2 첫 시험에서 판별하여 pinhole
역투영과 함께 revision으로 고정한다. Depth의 body→ego extrinsic과 촬영 시각의 EKF pose로
project-world 위치를 계산한다. 촬영 pose가 없거나 동기·보정·범위가 맞지 않으면 pair를 거절한다.
[CARLA depth 계약](https://carla.readthedocs.io/en/0.9.16/ref_sensors/#depth-camera)

객체별 거리의 첫 구현은 box 중앙 30% 폭과 높이 40~75%에서 9×9 표본을 뽑고, 양의 finite
깊이 중 인접 간격 `≤0.25m + 0.01×depth`로 연결된 가장 가까운 20점 이상 cluster의
중앙값을 사용한다. 유효 범위 2~25m, spread와 거리/pose 오차를 더한 uncertainty floor를
적용한다. 위치는 관측한 가시면의 대표점이며 class별 평가용 실제 외곽 center와 구분한다.
동일 track의 최근 3~5개 (0.2~0.4s) 원천 관측에 world 위치의 선형 적합을 적용한다.
촬영 pose로 ego motion의 영향을 제거한 world 속도를 reference 시각의 ego 속도와 비교해
상대 속도를 구한다. 조회 시 진행시킨 위치는 추정으로 표시하고 원래 관측에서의 age를 전달한다.
속도 미검증·연결이 끊긴 track은 `PositionOnly`의 보수적 이동 영역을 사용한다.
관측하지 않은 track의 시간은 갱신하지 않고 만료되면 제거한다.

독립 guard는 같은 depth를 지정 전방 통로에 투영한 표본으로 검출에 연결되지 않은
돌출 물체와 지원 부족도 확인한다. 평탄한 지정 경로의 지면·카메라 시야·차체 앞단에
대한 통로 지원 조건을 M11-2의 평면/빈 경로/replay 시험으로 고정한다. 미지원 통로,
장애 가능 box의 거리 누락, 입력 잘림/용량 초과는 `Incomplete`로 내보낸다.
이 상태에서 후보가 정지 여유를 증명하지 못하면 보호를 선택한다. 유효한 빈 검출도
지원 영역 내 관측이라는 의미를 갖는다. 차체 인접 사각은 사전 비어 있는 시험 배치와
기존 관측의 추적으로 제한한다. 완전 점유 지도는 개발 범위 밖이다.

## Classical Planner와 Controller 연결

구현 타입과 승인·제동 경계는 [Classical Planner 계약](../interfaces/classical-planner.md),
실제 장면과 물리 응답은 [M11-3 감사](../test-plan/evidence/m11_classical_v1/README.md)에 있다.

20Hz Classical Planner는 추정 rear axle을 고정 경로에 투영하고 route ceiling과
곡률·가용력·전방 객체 여유를 적용한다. 일정 간격의 경로 위치와 속도 제한을 계산한 다음,
가용 제동력 안에서 정지점부터 후방으로 속도 상한을 전파하고 현재 속도부터 가속/감속 한계로
2초 궤적을 적분한다. 선행 객체는 보수적 진행 하한을 사용하며 정지 물체·보행자는 정지선을
설정한다. 감속 목표의 기준 간격은 차체 외곽으로부터 `1.0m + 1.0s×ego_speed`다.
차선 변경·교차로 협상 없이 지정 경로에 남는다. Learned Planner를 호출하거나 출력을 기다리지
않으므로 원천 입력이 유효하면 독립적으로 fallback을 생성한다.

50Hz Controller는 anchor pose를 이용해 승인 궤적을 project world로 복원한다.
최신 유효 pose에 대한 앞으로의 경로점을 Pure Pursuit 수식에 연결한다. 기존 M8 fixed-route
경로와 동일한 조향 한계 ±0.3rad·slew 1rad/s를 적용한다. M11에서는 기존 lookahead를
승인 경로의 남은 길이로 제한한다. 이동 중 유효한 앞 점이 없으면 승인된 정지 절차 또는
보호를 선택한다. 정지에서 짧은 초기 경로는 검증된 앞 점 거리 >0.1m면 사용할 수 있다.
후보 교체 시 조향·PI 상태는 같은 epoch에 유지한다. 승인 궤적의 `plan age + 0.1s` 속도와
target speed 중 낮은 값을 controller 목표로 읽고, 최신 force governor와 기존 SpeedPI를
거쳐 `DerivedVehicleRequest`를 발행한다. 승인된 후보가 지정 통로 안에서 정지 차량 또는
보행자의 정지선까지 전진·정지를 요구하면, Controller/Coordinator는 보수적 정지 여유와
NormalStop의 감속 궤적을 검사해 정지 의도를 수용한다. 정적/보행자 정지 시험은 직선이다.
동일 세션에서 기존 stop/hold→인계를 따른다.
[횡제어](../interfaces/lateral-route-controller.md) · [종방향 정지 검증](../test-plan/carla-stop-protocol.md)

## Temporal Learned Planner

초기 모델은 객체별 공유 MLP(32차원)와 mask pooling, 1층 GRU(hidden 128), 출력 MLP(hidden 64)다.
MLP 단독은 시간학습 비교 기준이다. 소형 Temporal Transformer는 더 긴 문맥과 연산량 비교가
가능해 M12 후보로 둔다. 한 번에 12개 20Hz 행(최근 0.55s, 오래된 순서)을 읽는다.
각 추론은 hidden state를 0에서 시작하고, 같은 session의 유효 history만 쓴다.
M12에서 기간·hidden·객체 수를 바꿀 때 manifest schema revision을 구분한다.

| FP32 tensor | 축과 필드 |
| --- | --- |
| `ego[1,12,10]` | 각 행의 `v, ax, yaw_rate, cross_track, heading_error, route_speed_cap, propulsion, friction_braking, road_load_min, road_load_max` |
| `route[1,12,8,4]` | 각 행의 route projection에서 전방 0.5/1/2/3/4/6/8/12m 지점의 `x_ego, y_ego, yaw_ego, speed_cap` |
| `objects[1,12,8,18]` | `x_rel, y_rel, vx_rel, vy_rel, σ_x, σ_y, σ_vx, σ_vy, confidence, age_s, half_width, half_length`와 M10 class ID `[0,1,2,3,5,7]` one-hot(보행자, 자전거, 승용차, 오토바이, 버스, 트럭) |
| `history_mask[1,12], route_mask[1,12,8], object_mask[1,12,8], velocity_mask[1,12,8]` | 0/1. 빠진 행·경로·객체는 0 padding 및 mask. `PositionOnly`는 위치 mask 1, 속도 mask 0. 빈 객체 집합의 pooling 결과는 0. 마스크된 history 행은 GRU update를 건너뛴다. |
| `trajectory[1,21,4], target_speed[1,1], risk[1,1]` | `PlanCandidate`의 순서·단위. `risk`는 [0,1] 점수다. runtime status는 adapter가 관리한다. |

각 history 행은 당시 사용 가능했던 ego/scene을 보존한다. 재사용된 scene의 age는 각 행에서
원래 capture로 계산하며 새 관측으로 세지 않는다. route/객체는 그 행의 ego frame이다.
객체는 전방 경로에 걸칠 수 있는 후보를 먼저 두고 보수적 전방 거리, track ID 순으로 정렬한다.
고정 학습 scale/통계는 train partition에서만 계산하고 mask 전처리와 함께 export manifest에
보존한다. Safety와 Classical Planner는 top-8 절단 전의 전체 `MetricScene`을 검사한다.
12행 warmup 전에는 Classical을 사용한다.

초기 학습은 Classical Planner imitation이다. Teacher가 온라인 추정 입력만으로 그 release에서
낸 2초 궤적과 목표 속도를 label로 보존한다. Loss는 좌표·속도·목표 속도의 평균 Smooth L1,
yaw의 평균 `1−cos(오차)`, risk BCE의 합으로 시작한다. 각 항은 지정 feature/label 단위로
정규화하고 validation에서 checkpoint를 고른다. Risk label은 별도 GT 로그로 계산한다.
현재 속도를 2초 유지해 지정 경로를 주행한다는 가정에서 ego 외곽의 1m 팽창 영역이
스크립트 객체의 미래 외곽에 닿으면 양성이다. GT 및 미래 데이터는 온라인 feature와 분리한다.
학습 시 train/validation/독립 평가의 map 구간·route family·episode·actor script/seed
그룹을 분리한다. split과 평가 지표는 [검증 계획](../test-plan/m11-functional-protocol.md)을 따른다.

학습은 PyTorch, export는 FP32·고정 shape·ONNX opset 17을 초기 기준으로 한다.
M11-4에서 exporter와 ORT 버전 및 model/data/preprocessing SHA-256을 고정하고 native C++에서
CPU execution provider로 검증한다. manifest와 이름·형상·dtype·finite/range 조건을
검증한다. ORT는 빌드 옵션으로 추가하며 worker가 ONNX session과 입력 복사본을 소유한다.
결과는 bounded mailbox로 제어 owner에 전달하고, timeout/exception/초과 결과를 폐기한다.
기존 Python 인지 ONNX 환경과 모델은 보존한다. [PyTorch ONNX export](https://docs.pytorch.org/docs/stable/onnx.html) · [ONNX Runtime C++](https://onnxruntime.ai/docs/get-started/with-cpp.html)

M11-4의 Native shadow는 Classical이 실제 제어하는 동안 같은 원천의 Learned 후보를
공통 게이트에 전달하고 결과를 진단 trace에 기록한다.
[Native 인터페이스](../interfaces/learned-planner.md) · [수집 및 검증](../test-plan/evidence/m11_learned_v1/README.md)

## Safety Supervisor와 fallback

Host CARLA의 선택 계층은 `central/safety/plan_supervisor.cpp`에 있다. 동일 release의
Classical과 Learned는 각각 순서 상태를 보유한 `PlanGate`를 거친다. 기존 50Hz M8 제어는
선택 계획의 0.2초 목표 및 시간 보간 속도와 world goal을 사용한다. 10ms 배분에서는
실제 Controller request에 연결된 계획의 수명·최신 scene·pose·가용력·제동거리를 검사한다.
NormalStop 중 정차 root 갱신은 새 계획 admission에도 수행하며 원래 계획 기한을 적용한다.
[M11-5 구현·시험 근거](../test-plan/evidence/m11_supervisor_v1/README.md)

계획을 선택하거나 제어력을 배분할 때 최신 장면이 정차를 요구하면 아직 유효 시간이
남은 Classical·Learned 순항 계획도 거부한다. 추종 목표 속도는 0이다. 새로 검증한
정상 정차 계획이 있으면 선택하고 유효한 후보가 없으면 독립 보호를 요청한다.
[정차 요구가 바뀌는 반례](../../tests/integration/carla/m7_1f/classical_planner_test.cpp)의
`RecheckStopWhileAnEarlierCruiseIsStillFresh`는 1.5m/s 주행 중 새 정지 장애물을
관측하는 경우를 다룬다. `89cfaf3f`에서 이 반례를 포함한 34건을 Host와 Orin NX에서
각각 확인했다. 이 변경은 이전 실시간 시험에 사용한 격리 빌드에 포함되지 않았다.

두 후보를 같은 규칙으로 검사한다. Planner/MLOps는 Supervisor의 판단과 운행 권한을 쓸 수 없다.

1. session/clock/identity, ordering, schema/model revision, 모든 필드의 finite/range,
   현재 pose·wheel·BMS/Actual·권한 및 계획/장면 expiry를 확인한다. 같은 sequence의
   내용 변경, future/presession, 늦은 결과와 재생 결과를 거절한다.
2. 초기점은 anchor에서 0.10m·0.05rad 이내, 초기 속도는 anchor wheel 속도에서 0.15m/s
   이내다. 21개 전체 점과 구간을 검사한다. 전진 경로, 정규화 yaw, 경로 허용폭 안의
   차체 외곽, 구간 이동 거리와 평균 속도 적분 차 ≤0.05m, 이동 거리 >0.05m 구간의
   접선·yaw 차 ≤0.10rad, route cap, 곡률 ≤0.05m⁻¹ 및 조향
   ±0.3rad·slew 1rad/s를 적용한다. 0.1s 구간 가속도는 기존 [-5,+2]m/s²와 live
   force interval의 교집합 안이어야 한다. Pose/진행 오차를 현재 상태에서 다시 확인한다.
3. Ego의 swept footprint을 점 사이까지 검사한다. 객체 외곽·상대 운동,
   Localization·depth·속도 불확실도를 팽창한 영역을 사용한다. 속도가 없으면 해당 class의
   사전 등록 이동 한계로 영역을 팽창한다. 전방 시야/지원을 넘는 궤적·정지 여유도 거절한다.
   정지 여유는 적어도 `v × (현재 scene age + 20ms + 230ms) + v²/(2 × a_brake) + 1.0m`다.
   `a_brake`는 friction-only 가용력과 검증된 M8 정지 요구를 함께 반영한 보수적 크기(최대 1m/s²)다.
   보장 가능한 양의 감속이나 충분한 관측 범위가 없으면 정상 전진을 승인하지 않는다.
   충돌 위험은 현재 실측 속도·권한으로 재평가하며, risk 점수는 진단·평가에 사용한다.
4. 최신 예정 계획의 admission에서 승인된 Learned가 없으면 승인 가능한 독립 Classical을
   선택한다. 이 결정이 이전 계획의 사용을 끝내고 다음 Controller release 이내(≤20ms)에
   fallback을 사용한다. 제어 시점 재검사에서 AI만 거절되면 보관한 같은 slot의 Classical
   후보를 동일한 현재 입력으로 검사한다.
   유효한 Classical도 없거나 공통 필수 입력/권한이 무효면 첫 검출 release에
   `VehicleCoordinator::request_protection`과 기존 로컬 보호 경로를 선택한다.
   이전 정상 계획 연장은 허용하지 않는다. 보호는 새 전역 INIT까지 latch한다.
5. 보호 없이 Classical로 전환한 경우 정상 Learned 후보가 계획 3회 연속 승인된 뒤
   Controller가 다시 사용할 수 있다. 만료나 재거절은 카운트를 초기화한다.
   NormalStop 인계가 시작되면 동일 세션에서 다시 주행하지 않는다.
   시작 이후 정차 의도의 갱신은 새롭게 검증된 stage/scene에 묶고, 기존 PowerDown과
   StopLease/ACK의 BMS·Actual·권한 조건을 적용한다.

기하 수치의 fixture 허용오차, 물체 가시 범위와 보수적 class envelope는 단계별 gate 전에
프로파일에 고정한다. 후보가 불안전하면 Classical에도 같은 충돌·가용력 gate를 적용한다.
상위 거절 사유, 처음 검출 시각, 선택 계획 및 `request sequence`를 기록한다. 보호 요청은
기존 monitor/DTC와 응답에 상관시킨다. 정상 fallback은 운행 전환 이벤트로 기록한다.
[기존 보호·진단 계약](../requirements/safety-requirements.md)

## 실행 주기와 시간 계약

모든 기능 기한은 기존 M7 10ms 물리 frame/simulation clock에 맞춘다. 최초 세계 binding을
기준으로 입력 수용 → EKF → 사용 가능한 영상 pair/metric fusion → 예정 Planner/선택 →
Controller → 기존 관리/배분 순이다. Planner의 위상은 최초 정상 촬영 pair의 배리어 slot을
기준으로 잡는다. 이후 매 5번째 물리 frame에서 실행하므로 10Hz pair가 매 두 번째 release에
먼저 전달된다. 누락 뒤에도 일정한 release를 유지한다. 기존 Controller와 하위 owner의
위상·회귀 프로파일을 보존한다. 센서와 첫 Classical 계획이 준비될 때까지 기존
non-driving 초기화 경계에서 대기하며, 정상 출력 수용에는 기존 VCU 권한이 필요하다.

| 생산·소비 | 논리 주기와 기한 |
| --- | --- |
| 물리·wheel / IMU / GNSS | 물리와 IMU 10ms, GNSS 100ms 목표. wheel/Actual은 확인된 기존 취득·수신 경로를 사용한다. EKF 입력 IMU age≤20ms, wheel age≤30ms, GNSS Valid age<150ms. 같은 frame 원래 timestamp를 대조한다. 이전 frame의 지각 결과는 기록 후 폐기한다. |
| Localization | 100Hz predict/update. 해당 frame에서 실제 전진한 IMU/wheel/수정 source만 기록하고 원본이 없을 때 controller 신선도를 인위적으로 진행시키지 않는다. Controller용 신규 `RoutePose` age≤30ms 및 strict source/sequence를 적용한다. |
| RGB/depth → World Model | 실제 2K RGB/depth 10Hz, 원본 촬영+4 physics frame의 M10 기능 배리어에서 쌍을 공급한다. World Model은 새 pair에서만 갱신하고 원본 scene expiry=`capture+200ms`로 고정한다. Planner/Controller는 current pose로 조회하되 같은 scene의 시간/ID/수명을 유지한다. |
| Planner/Supervisor | 20Hz. release `t`에서 causal 입력을 고정한다. `t+10ms` admission에서 해당 후보만 비교한다. 그때 미완료·미수신인 AI는 timeout 처리한다. 추론 worker와 제어 owner 경계를 유지한다. exclusive plan expiry는 `min(t+80ms, scene.expires_ns)`다. 정상 갱신 시 50ms 계획 주기와 10ms admission, 20ms Controller의 위상 차를 수용한다. Schedule 위상·wait·late 결과를 기록한다. |
| Controller | 50Hz. 승인 계획을 유효기간 내 재사용할 수 있다. 매 release에서 현재 pose/wheel/Actual/force/permission, 충돌 여유 및 명령 expiry를 재검사한다. 계획 anchor·history는 계획의 provenance이며 현재 motion feedback에는 새 원천을 요구한다. |
| Central VCU / Zone / Leaf | 기존 관리·배분/ECU release, 각 원천·authority 및 command expiry/timeout을 적용한다. 배분은 상위에서 전달된 expiry를 초과해 명령을 갱신할 수 없다. 정확한 dependency/cap 적용은 아래 경계를 따른다. |

기존 속도 전용 `PlannerProposal`의 `source+30ms+1ns`는 현재 20ms 상태 bundle용이다.
2K·10Hz 장면에 같은 시간을 적용하면 최초 사용 시점(+40ms)부터 이미 만료된다.
M11 scene, plan 및 현재 제어 입력은 별도 계약이다. `VehicleInputDependency.source_time_ns`에는
기존처럼 현재 wheel/pose 중 가장 오래된 물리 원천을 넣고 BMS power 원천을 별도 보존한다.
`VehicleRequest.source_time_ns`는 실제 Controller release다. 원래 장면과 plan source는 선택
기록에서 request sequence로 연결하고 둘의 기한을 request/input expiry 상한에 포함한다.
즉 `request.expires = min(기존 request/input/power expiry, plan expiry, scene expiry)`이며
입력 expiry에도 상한을 적용한다. 이를 통해 배분/하위 명령/재갱신이 그 기한을 상속한다.
새로운 child wire field는 필요하지 않다. NormalStop의 의도 요청에는 기존 age와 60ms 갱신
수명 및 plan/scene의 남은 기한을 적용하며, 누락 시 기존 보호를 사용한다.
현행 wheel/Actual 30ms, BMS 메시지/물리 dependency, permission, native 2/4ms 감시와
CAN/P05 검사는 계속 적용된다. [제어 입력 코드](../../central/longitudinal/speed_request.cpp) · [배분 기한 검사](../../central/control_allocation/control_allocation.cpp) · [기존 주기](../requirements/timing-requirements.md)

원본 simulation clock의 source→candidate→request→Actual→CARLA response와 별도로
wall monotonic clock의 취득/수신, depth/RGB·추론 완료, queue/wait/run 시간, 물리 tick 및
실시간 비율을 기록한다. 두 clock의 ns를 서로 빼지 않는다. 기능 배리어의 벽시계 대기·실행시간
측정은 M12 wall-clock 수용 및 보드 최적화의 입력이다.
