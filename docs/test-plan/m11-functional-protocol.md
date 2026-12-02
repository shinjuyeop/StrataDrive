# M11 Host 기능 검증 계획

**M11-5 CLOSED — Learned Planner & Safety Supervisor Functional Integration**.
**M11 CLOSED — Simulation-time Functional Integration**.
M11-0에 정한 값은 이 기능 프로파일의 사전 판정 기준이다.
[F04 최종 실측](evidence/m11_following_v1/README.md) · [초기 M11-5 기능 시험](evidence/m11_supervisor_v1/README.md)
기준을 바꾸는 경우 다음 실행 전에 변경 근거·영향·revision을 기록하고 이전 결과를 남긴다.
[아키텍처·인터페이스](../architecture/m11-planning.md) · [M11-1 결과](evidence/m11_localization_v1/README.md) · [M11-2 결과](evidence/m11_metric_world_v1/README.md) · [M11-3 결과](evidence/m11_classical_v1/README.md) · [M11-4 결과](evidence/m11_learned_v1/README.md) · [추적성](requirements-traceability.md)

## M11-0 사전 확인

기존 SDK로 Town03_Opt·Town04_Opt 각 4개 좌표의 수평 투영 왕복 오차 <1mm를 확인했다.
10ms 격자의 nominal 영상·제어 위상 20개 조합을 계산했을 때 Controller에서 최대 장면
나이는 140ms, 최대 plan age는 50ms였다. 기존 native fixture 32개 테스트를 통과했다.
센서 콜백, 추정 pose 사용 및 실제 차량 응답은 아래 단계에서 시험한다.

## 시험 범위와 공통 판정

기존 CARLA 0.9.16, MKZ/NoDrive 320 solver substep, 기존 EV·CAN/P05·권한과 10ms 물리
격자를 사용한다. 맑은 낮, 평탄한 포장, 단일 ego와 단순 고정 경로에서 계획 속도 상한을
2.0m/s(7.2km/h)로 둔다. 직선과 완만한 곡선은 Town04_Opt에 등록된 M8 S02 경로의 직선과 곡선에서
짧은 구간을 선택한다. 사람이 접근하는 정지와 선행 객체는 가시·통로가 확인된 지정 직선에서
별도 시험 확장으로 등록한다. 경로·속도·차량·actor 배치, onset과 노이즈 seed는 stage 전
고정한다. 정상 S01–S03 및 전체 0–40km/h Reference의 수용은 기존 요구로 관리한다.
[M8 고정 경로](carla-reference-protocol.md) · [Reference ODD](../requirements/system-requirements.md#reference-odd)

- 정상 시험에 기존 INIT/8-role, RunLease, 배분→CAN/P05→원본 Actual→Plant
  Adapter→CARLA apply와 solver/EV 정산을 요구한다. 정상 구간에 예기치 않은 보호·
  미완료 정산·비정상 명령 0건, 외부 ego actuation writer 0개, collision event/GT 접촉
  0건이다. 이벤트와 원본 pose에서 물리 결과를 독립 재계산한다.
- 같은 route/actor script, seed, 센서와 제어 설정을 사용하는 Classical과 Learned
  실행을 쌍으로 비교한다. 각 필수 조건은 새로운 episode 두 번에서 각각 통과해야 한다.
  계획기 수준의 고장 조합은 deterministic replay에서 추가 검증한다. 실패 실행을 보존한다.
- 위치·추종·동작 오차의 p95는 nearest-rank를 사용한다. GT는 actor 원점에서 동일
  axle geometry로 변환한다. 오차·중단·미관측 분모를 함께 기록한다. 불리한 표본을
  제거하지 않으며 유효 출력과 평가 가능 GT의 coverage를 별도로 보고한다.
- map/XODR, 경로·프로파일, sensor/보정/노이즈/seed, 실행 코드·binary·model SHA-256,
  plan 및 controller release와 선택 사유, current/원천 lineage, request·배분·Actual 및
  GT 분리 로그를 보존한다. clock별 latency·min/p50/p95/p99/max와 drop/miss·coverage,
  벽시계 대비 simulation 진행 비율을 별도 보고한다. 장면 원본의 같은 episode/시간과
  late/stale 명령 0건은 producer 외부 감사에서 검사한다.
- 기본 게이트 후 선택으로 밀도·가림·편향 noise를 스트레스 시험한다. 차선 변경·복잡한
  교차로·전체 ODD/실차, 추가 M10 학습·렌더러 개선, TensorRT·양자화, Jetson 배포는
  별도 범위다. M10의 벽시계 통합과 보드 최적화는 M12에서 진행한다.

## 단계와 종료 기준

| 단계 | 구현과 재사용 | 정량 완료 조건 · 예상 인일 |
| --- | --- | --- |
| M11-0 | 저장소 조사, 아키텍처·시간·기능 프로파일의 사전 기준과 착수 순서 등록 | 계획 문서, ADR, 추적성 연결 및 main 반영. SDK 수평 좌표 변환 확인 |
| M11-1 Localization | M7 GNSS/IMU 추가 및 원래 wheel, M8 `RoutePose`·고정 경로를 이용한 shadow 및 추정 pose 폐루프. 영상 의존 없는 별도 프로파일 | 직선·곡선 두 경로에서 각 2 seed. 정상 pose coverage ≥99%의 예정 release, 수평 위치 p95 ≤0.30m, yaw p95 ≤3°, 속도 절대오차 p95 ≤0.20m/s. 초기 pose는 기존 M8 0.30m/3° 진입 gate 통과. 고장 4종의 원천 거절 및 만료 검사 통과. **2–3일** |
| M11-2 Metric World Model | M10 2K receiver/track 및 EKF history에 depth 추가. 양쪽 plane 투영과 독립 depth 통로 audit | 구간 [2,5), [5,12), [12,25]m 각각 평가 가능한 가시 표적 ≥30 frame, 정지·이동 각 2 episode. 선언한 지원 영역의 pair/관측 가능 coverage ≥95%, 거리 p95 ≤max(0.35m, 5%×실거리), 유효 속도 p95 ≤0.50m/s 및 3개 이상 연속 가시 표본의 속도 coverage ≥90%. 오정합·가림·새 ID·range/expiry/미관측을 올바르게 표시. **2–3일** |
| M11-3 Classical Planner | 보수적 속도·경로 생성, 공통 계획 검증의 필수 gate, M8 Governor·SpeedPI·Pure Pursuit·NormalStop 역학/세션 재사용 | 아래 M11-F01~F04를 Classical로 충족. playback에서 계획/장면 expiry 상한, pose/Actual 30ms와 기존 route 회귀, 정상 stop 인계를 검증. 같은 관측값으로 같은 계획을 재생. Teacher 수집은 여기서 시작. **2–3일** |
| M11-4 Temporal Learned Planner | 고정 teacher·feature adapter, 분리된 split, GRU 학습과 ONNX, C++ ORT shadow | 아래 독립 평가 기준과 tensor parity 통과. late/shape/model hash/NaN/timeout은 각각 replay에서 검출. Native shadow에서도 수집과 같은 feature를 재생하고 raw actuator 출력 경로 0개. **3–5일** |
| M11-5 safety/폐루프 | 공통 guard 완성, Learned 검증·독립 fallback·보호 전환, 기존 coordinator/diagnostics·Actual 감사 | F01~F07과 고장 replay 종료. 마지막 독립 검증에서 늦은 AI 채택과 명령 expiry 위반 0건. 동일한 base profile의 영향 범위 CTest/Python 회귀 통과. **3–6일** |

M11-1~5 예상 작업량은 1인 기준 **12–20 인일**이다. CARLA 기동, 독립 감사,
데이터 수집 및 재시도 소요는 실행 기록에서 분리한다. M10의 wall 최적화는 포함하지 않는다.

## 폐루프 필수 시나리오

| ID | 입력·모드 | 기능 성공 기준 |
| --- | --- | --- |
| M11-F01 | 무장애물 직선, 2.0m/s 목표 | 지정 구간 ≥10m의 진행을 완료하고 3초 plateau 속도 MAE ≤0.20m/s, 최고 ≤2.2m/s. 정상 권한과 Actual 이력 유지. |
| M11-F02 | 완만한 곡선, 곡률이 0.001~0.05m⁻¹인 지정 구간 ≥10m | 원본 rear-axle 횡오차 p95 ≤0.30m, 최대 ≤0.60m, heading p95 ≤3°. 사전 지정 종점 도달, 실제 조향 범위·slew 통과. |
| M11-F03 | 정지 차량과 접근 보행자, 각각 1.5m/s 접근 | 첫 위험 확인으로부터 동작이 연결된 정상 Brake Actual ≥45kPa를 ≤230ms 내 관측. ≤5s 내 속도 ≤0.05m/s, GT 외곽 여유 ≥1.0m. 기존 60ms 확인, StopLease/ACK, original BMS Off·Complete와 마지막 1초 정차 유지. 보행자는 시험 동선에서 최소 여유까지 접근하고 멈춘다. |
| M11-F04 | 2.0m/s 목표로 주행하다가 같은 경로의 선행 차량이 1.0m/s로 유지 | 감속 후 사전 지정 3초 추종 구간에서 평균 속도 차 ≤0.25m/s, GT 외곽 간격 항상 ≥1.0m, 해당 plateau의 간격 p95 ≤5.0m. 해당 구간에서 정상 정지 전환 및 보호 0건. |
| M11-F05 | 고정 모델을 사용한 동일 F01–F04, warmup 이후 정상 값 | 모든 폐루프 수치를 각각 충족. warmup 뒤 주행 가능한 Controller release 중 ≥90%에서 검증된 Learned의 경로와 속도가 실제 request에 연결된다. 최소 50개 eligible release를 episode별로 확보한다. 기존 정상 정차 인계 뒤는 분모에서 빼고 수를 따로 기록한다. |
| M11-F06 | 정상 Learned 주행 중 AI timeout과 invalid(별도 주입), Classical 입력 정상 | 감지 이후 AI 사용 0건. ≤20ms에 승인 Classical request 또는 이미 승인된 정지 절차 갱신. 권한·원천 유효, 조향 slew·가속 한계 유지, 보호 0건. 정상 AI 복귀는 연속 3회 검증으로 확인한다. |
| M11-F07 | Learned 사용 중 AI 오류와 Classical 후보 무효 또는 공유 필수 입력 만료 | 처음 판정 release에 기존 보호 선택. 이후 정상 신규 승인·갱신 0건. 가용 actuator가 있는 직선에서 원본 torque 절댓값 ≤1N·m, Brake ≥1MPa가 보호 선택 후 ≤230ms에 함께 관측되고 ≤5s 내 정지. 입력 복원만으로 구동하지 않으며 명시적 INIT 전 latch를 유지한다. |

F03의 시험 배치는 사전에 차량 외곽·객체 경로를 확인하여 새 관측부터 안전 감속을 시작할
시간을 확보한다. 차량의 외곽은 평가 로그로 재계산한다. 보호 반응은 실제 가용 actuator가
있는 조건에서 판정한다. NormalStop Complete와 보호 정차는 서로 다른 종료 상태다.

Replay 고장은 malformed tensor/NaN, future/wrong epoch/sequence mutation, late inference,
plan expiry, 깊이 또는 RGB frame mismatch/stale/빈 관측, stale pose/wheel, force/BMS
unavailable 및 유효 가용력 감소, 충돌·가속·곡률 위반을 포함한다. 정상/고장마다
expiry 바로 전·같은 시각·직후를 주입한다. 초기 risk가 낮으면서 위험한 궤적을 거절하고
risk 값이 큰 경우에도 별도의 물리 규칙을 적용함을 확인한다. Clock 이상과 하위 guard
거절은 기존 M7~M10 SIL 회귀에 연결한다.

## Learned 데이터와 독립 평가

- 각 split은 별도 route/road-segment family와 actor script·seed 그룹을 사용한다.
  같은 경로의 crop/반대방향·같은 episode history·같은 frame hash를 분할하지 않는다.
  train ≥48, validation ≥12, 독립 평가 ≥12 episode에서 빈 길·곡선·정지 차량·보행자·
  선행 차량을 포함한다. validation과 독립 평가 각각 양성/음성 risk label ≥100 release
  및 조건별 ≥2 episode를 확보한다. map/XODR·route/actor/seed/episode manifest를 수집 전
  고정하고 group overlap/hash 감사를 한다.
- Teacher 궤적과 입력 feature는 release 시각에 고정한다. 별도 로그의 미래 GT는 risk
  label과 평가 오라클에서만 join한다. 원시 입력에서 feature 재생성 시 미래 timestamp·
  GT/ActorSnapshot 필드 혼입 여부를 검사한다. Validation에서만 모델/통계/기법을 선택하고,
  독립 평가는 checkpoint·model hash와 평가 코드 봉인 뒤 실행한다. 독립 평가 사용 후
  모델을 바꾸면 새로운 미사용 그룹으로 판정한다.
- Teacher 대비 p95 ADE ≤0.30m, p95 FDE(2.0s) ≤0.60m, target-speed MAE ≤0.25m/s,
  risk ROC-AUC ≥0.70을 독립 평가에서 요구한다. ADE는 궤적당 0.1~2.0s 좌표 오차 평균,
  FDE는 끝점 좌표 오차다. risk 점수의 분포와 오분류 사례를 기록하며 확률 해석을 보류한다.
  warmup/유효 입력을 제외한 출력 누락·거절도 별도 분모로 보고한다.
- 같은 평가 tensor로 PyTorch, Python ORT, C++ ORT 결과를 비교한다. 고정 shape/dtype
  일치, finite, 출력 최대 절대 차 ≤1e-4를 요구한다. padding·빈 객체·최대 객체·경계
  feature와 변조된 manifest를 별도 시험한다. 폐루프에서는 oracle clearance, 추종/감속
  성능, 보호/fallback count, 대응 지연·AI 실제 사용률을 동일 Classical 대비 함께 보고한다.
  Teacher의 성능 초과는 종료 조건에 두지 않는다.

## M11-1 착수 순서

1. M7 기능 fixture build에서 `cmake --build build/m7-functional --target m7_wheel_shadow m7_functional_test`로
   기존 native owner와 회귀 테스트를 준비한다. M8 [경로 프로토콜](carla-route-protocol.md)의
   Town04_Opt M8 S02 경로의 직선·곡선 waypoint를 후보로 검증한다. 기존 파일은 보존하고 2.0m/s의 짧은
   직선·곡선, 시작 자세·앞뒤 구간, 독립 seed와 geometry를 별도 실행 manifest에 등록한다.
2. 기존 `m7_1o_run.py`와 `m7_1q_probe.py`의 10ms 물리 입력 경계에 GNSS/IMU 수집
   옵션을 연결한다. 현재 M8 route와 M10 camera 옵션은 각자 입력과 horizon을 검증하므로
   새 기능 프로파일에서 기존 runner의 수집·감사 경계를 재사용한다.
   wheel packet, 엄격한 frame/elapsed 매칭과 개별 source ns를 사용한다. `GNSS → SDK
   geolocation inverse → y-left`, IMU 축/gyro 부호와 static lever arm을 수치 fixtures로
   먼저 검증한다. sensor fixture와 evaluator log를 나누고, online payload에서 실제 sensor
   world transform과 `ActorSnapshot` 접근이 없음을 테스트한다.
3. 첫 노이즈 프로파일은 GNSS 수평 σ≈0.08m(지도 국소 Jacobian으로 위·경도 degree 환산),
   gyro z σ=0.003rad/s 및 bias=0.005rad/s, 가속 x σ=0.05m/s²다. seed 11·29를
   센서별로 기록하고, zero-noise replay와 정지 bias 추정을 먼저 검증한다. IMU
   `sensor_tick=0`, GNSS 목표는 0.099999s이며 원본 cadence로 확인한다. 최초 정지 샘플
   동안에는 기존 non-driving INIT를 사용한다. 운동 중 별도 취득/응답에서 raw GNSS/IMU
   noise와 wheel slip, innovation rejection을 기록한다.
4. `central/vehicle_state`의 C++ EKF와 typed input을 기존 native frame owner에서 shadow
   실행한다. 입력이 없으면 GT pose로 대체하지 않는다. GT는 독립 audit에서만 사용해
   오차·원천 latency를 재계산한다. shadow가 M11-1 기준에 도달하면 opt-in으로
   controller의 `RoutePose`를 추정값으로 제공하고 같은 직선/곡선을 새 episode에서 검증한다.
5. GNSS dropout(150ms/250ms 경계), IMU dropout(20ms), stale/replayed wheel(30ms),
   wrong epoch/clock 또는 역행을 각각 재생한다. 유효하지 않은 추정의 제어 수용 0건,
   정상 주행 중 보호 요청은 무효를 처음 판정한 20ms release 이내이며 authority·원천
   회귀가 없어야 한다. 같은 초기화와 profile hash로 raw sensor→추정→차량 응답의
   원본/검색 가능한 요약을 보존한다.

## 주요 위험과 책임자 검토

| 위험 | 조기 검증과 후속 결정 |
| --- | --- |
| GNSS/IMU의 취득 위상과 낮은 속도의 yaw 관측성 | M11-1에서 실제 원본 cadence·projection·bias·정지 INIT·wheel slip을 먼저 확인한다. startup 접선 prior 범위 밖을 별도 기록한다. 프로파일 route/장착/노이즈 값은 첫 실행 전에 고정한다. |
| Depth–RGB 좌표·가시성 및 box의 배경 오염 | M11-2 입구에서 plane·occlusion·시간 불일치와 정적/동적 표적을 감사한다. 가시 통로와 불확실성, class 이동 한계는 평가 전에 고정한다. RGB-only 동등성은 후속 설계다. |
| 10Hz 장면과 20Hz/50Hz 계획·제어의 expiry 경합 | 합성 경계 및 실제 trace에서 최초/연속/누락 pair, 동일 시각 순서, 요청→배분→Actual 기한을 입증한다. 현재 source/command 수명을 늘려 pass 처리하지 않는다. |
| Teacher 편향, feature/GT 누출, ORT parity | 그룹 split과 봉인, causal replay, dtype/shape parity, closed-loop A/B와 failure 분모로 검증한다. ORT/export 버전은 M11-4에서 고정한다. |
| 저속 가용 제동력·경로 추종과 측정 오차 | 먼저 Classical에서 검증하고 안전 여유가 입증된 조건으로 실행한다. Force/load 보정과 stop handoff 대조는 M11-3에서 고정한다. |

프로젝트 책임자는 계획 속도 상한 2.0m/s, CARLA Depth, 정지 여유 1.0m와
별도 불확실성, 초기 48/12/12 episode 기준을 승인했다. 새 센서 실측과 차량 실행
결과는 [단계별 증거](README.md)에 연결한다.
