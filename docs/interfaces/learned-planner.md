# M11 Temporal Learned Planner

옵션 빌드의 `central/planning/learned_planner.hpp`가 원본 EKF pose·IMU·MetricScene·가용력을 읽는다.
`LearnedShadow`는 단일 제어 owner에서 호출하며 작업자에 FP32 사본을 전달한다.
Shadow의 Classical 권한은 같은 실행의 `classical_control` 원천에서 감사한다. 감독 모드의
`plan_request`는 실제 선택의 원천 release·sequence·revision·목표 속도·goal을 기록한다.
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
owner는 모든 release의 source 순서를 검사하고 같은 세션의 게이트 sequence·stamp를
누락과 거절을 지나서도 보존한다. Native manifest에서 revision과
ONNX SHA-256을 검증하고 해시를 확인한 바이트로 session을 연다.
`PlanCandidate`의 anchor·capture·force·route·calibration·feature·model revision은 신뢰된
어댑터가 바인딩한다. 게이트 수용 시에도 shadow 결과는 진단 trace로 전달한다.
[Native 코드](../../central/planning/learned_planner.cpp) · [ONNX Runtime C++](https://onnxruntime.ai/docs/get-started/with-cpp.html)

감독 모드는 `--learned-control MANIFEST`로 활성화한다. 같은 원본의 Classical 및 Learned
후보를 독립 검증한다. Controller는 안전하게 승인된 후보의 경로와 속도를 사용한다.
배분에서는 실제 request에 연결된 계획과 최신 안전 여유를 검사한다. 동일 release의 유효한
Classical은 Learned 거절 시 사용하고, 연속 3건 승인 뒤 Learned로 복귀한다. 공통 입력 또는
두 후보를 잃으면 보호를 선택하고 새 INIT까지 유지한다.
[M11-5 기능 근거](../test-plan/evidence/m11_supervisor_v1/README.md)

봉인된 GRU의 기준은 manifest V1과 revision 4202다. 실험용 manifest V2의 revision 4203은
같은 ONNX와 관측 객체용 감속 디코더를 사용한다. raw 궤적과 변경 궤적, 학습 속도 잔존
비율을 각각 기록한다. 4203의 수용 상태는 기능 근거에 기록한다.

Manifest V3의 revision 4204는 같은 ONNX와 입력 schema를 사용한다. 경로 내에서 위치·속도가
확인된 이동 차량에 대해 관측 간격, scene age, 다음 수용 주기와 가용 제동력으로 초기 속도와
궤적을 제한한다. `learned_shadow.following`에는 추가 속도 상한과 일정 anchor 속도로 재계산한
대조 결과가, `adjusted`에는 게이트에 전달한 21점이 들어간다. Controller의 목표·goal과 원본
CAN/P05를 대조해 실제 학습 기여를 평가한다. [F04 상세와 수용 판정](../test-plan/evidence/m11_following_v1/README.md)
