# M11-4 Temporal Learned Planner

옵션 빌드의 `central/planning/learned_planner.hpp`가 원본 EKF pose·IMU·MetricScene·가용력을 읽는다.
`LearnedShadow`는 단일 제어 owner에서 호출하며 작업자에 FP32 사본을 전달한다.
기존 Classical 제어 권한은 같은 실행의 `classical_control` 원천에서 감사한다.
[Classical 인터페이스](classical-planner.md) · [M11 기능 프로토콜](../test-plan/m11-functional-protocol.md)

| 전달 항목 | 계약 |
| --- | --- |
| 입력 | `ego[1,12,10]`, `route[1,12,8,4]`, `objects[1,12,8,18]`, history·route·object·velocity mask. 같은 clock·epoch의 50ms 간격 원본 12행을 오래된 순으로 배치한다. 객체 위치 및 속도 mask를 독립 유지한다. |
| 객체 선택 | 경로 방향의 보수적 외곽과 위치·속도 불확실성으로 통로에 진입 가능한 객체를 우선한다. 그 뒤 전방 거리와 track ID 순으로 최대 8개를 인코딩한다. 공통 게이트는 원본 전체 scene을 읽는다. |
| 출력 | `trajectory[1,21,4]`의 anchor 상대 x·y·yaw·v, `target_speed[1,1]`, `risk[1,1]`. 0.1초 간격의 2초 궤적이며 목표 속도는 0.2초 점의 속도다. 위험 점수는 진단·평가에 기록한다. |
| 물리 디코딩 | 모델의 학습된 20개 속도 변화 요청을 현재 추진·제동 및 제한 속도로 제한하고 사다리꼴 적분으로 진행량을 얻는다. 각 진행량에서 관측 시점의 경로 점을 보간한다. 결과에는 anchor, 속도 및 yaw를 포함하며 전체 raw 출력에 기존 `PlanGate`를 적용한다. |
| 정상 정지 의도 | 어댑터가 고정 원본으로 `PlanningRoute::limits`의 유효 관측 및 정지 조건을 계산한다. 위험 점수와 Teacher 계획은 정지 의도의 입력 경계 밖에 있다. |
| 시각 및 만료 | 20Hz release, simulation admission은 원본 release+10ms, plan 만료는 `min(release+80ms, 원본 scene source+200ms)`. 실제 wall 추론 지연을 별도로 기록한다. 이식 시 wall 대기 정책은 simulation barrier에서 분리한다. |
| 오류 | warmup, input, identity, expired, timeout, unavailable, shape, numeric, exception, gate rejected, accepted를 기록한다. Warmup과 신원 단절 뒤에는 12행을 다시 축적한다. |

Worker는 CPU EP용 ORT 1.23.2 session을 소유한다. 입력·결과는 각각 한 건만 점유하며,
다음 release에서 늦은 결과를 같은 시각으로 재사용할 수 없다. 늦게 완료되면 원래
sequence와 wall 추론 시간 및 큐 진입부터 완료까지 걸린 시간을 별도로 남긴다.
owner는 모든 release의 source 순서를 검사하며, 거절 뒤의 새 admissible 구간에서는
해당 구간의 첫 후보부터 공통 게이트의 연속성 상태를 다시 시작한다. Native manifest에서 revision과
ONNX SHA-256을 검증하고 해시를 확인한 바이트로 session을 연다.
`PlanCandidate`의 anchor·capture·force·route·calibration·feature·model revision은 신뢰된
어댑터가 바인딩한다. 게이트 수용 시에도 shadow 결과는 진단 trace로 전달한다.
[Native 코드](../../central/planning/learned_planner.cpp) · [ONNX Runtime C++](https://onnxruntime.ai/docs/get-started/with-cpp.html)

M11-5에서는 봉인된 독립 평가 및 shadow 결과와 이 계약을 입력으로 삼는다. Supervisor는
같은 원본의 Classical과 Learned 후보를 독립 검증하고, 선택한 후보의 현재 pose·wheel·가용력과
expiry를 50Hz 제어 release 및 명령 credit 경계에서 확인해야 한다. 실제 권한과 fallback은
F01~F07 폐루프 근거로 검증한다. [M11-5 수용 기준](../test-plan/m11-functional-protocol.md)
