# 로드맵과 미결정 항목

M12는 Host–Orin NX–CARLA 분산 통합과 실측된 보호 범위까지 부분 수용한다. M13의 SIL 회귀·추적성 작업은 착수할 수 있다. 960×576 AI Shadow의 30초 반복과 장시간 운용, 2K Reference wall-clock, AI Active 폐루프는 조건별 검증으로 남긴다. [최신 M12 인수](../deploy/m12-runtime-qualification.md)

M12-RB에서 봉인 v3 13회를 재생하고 NX 저속 직선 8초·30초를 각각 3/3 통과했다. 30초 곡선은 2/3이다. M12-4에서 Host wire 쓰기의 파일 대기를 확인했고, 같은 매체에 공간을 미리 확보한 후보는 독립 곡선 인수에서 정차 후 NX Front 슬롯을 누락했다. 실행 시작 구간의 2ms 경계와 정차 후 CPU 경합에 의한 Front 누락을 재현했다. 정차 완료 epoch에 한정해 Front의 남은 4ms 기한을 사용했고, 차량 RGB·Depth부터 NX 추론·Host shadow 관측까지 같은 노출로 연결했다. Drive 최초 거부는 HV dependency 30ms 초과로 확인됐다. 연속 490쌍을 실제 NX Metric World Model에 연결했고 F04 고정입력에서 planner와 supervisor까지 검증했다. 비영상 정차 후 최종 정산과 AI 정상 주행 30초 공동 인수는 남아 있다. 2.0m/s 직선에서는 NX Plant 본문 지연을 별도로 추적한다. M13은 실제 저속 wall 제어·보호와 simulation-time AI를 각각 판정한다. M14는 ODD 재정의 후 20→40→60km/h로 확장한다. [연속 AI·Runtime 결과](../deploy/m12-4-continuous-ai.md) · [정차·카메라 비교](../deploy/m12-4-stationary-shadow.md) · [M12-4 결과](../deploy/m12-4-runtime.md) · [운영 프로파일](../deploy/m12-runtime-rebaseline.md) · [속도 단계별 검증](../deploy/m12-review.md#m14)

현재 구현·검증·OPEN은 [프로젝트 상태](project-status.md)에서 관리한다.
이 문서는 남은 단계의 산출물과 결정할 항목만 다룬다.

<a id="m9-시작-범위"></a>
과거 M9 착수 범위는 [구현 이력](archive/implementation-history.md#m9-이번-후속-구현)에 보존하며,
현재 종료 범위는 [프로젝트 상태](project-status.md#m9-기능-범위-마감)를 따른다.

## 후속 단계

| 단계 | 산출물 |
| --- | --- |
| M10 | 2K·10Hz Host SIL의 [Simulation-time Functional Integration CLOSED](test-plan/evidence/m10_simulation_stop_v1/README.md). [Wall-clock 실시간 통합은 Partial / OPEN](test-plan/evidence/m10_stop_closeout_v1/README.md)이며 M12로 이관했다. |
| M11 | **CLOSED — Simulation-time Functional Integration**. 4204의 선행차 추종, Learned 실제 권한, Classical 전환 및 보호를 기능 시험에서 수용했다. [F04 최종 결과](test-plan/evidence/m11_following_v1/README.md) · [단계별 게이트](test-plan/m11-functional-protocol.md#단계와-종료-기준) |
| M12 | 저속 분산 통합 부분 수용. 960×576 Shadow의 30초 직선·곡선 반복과 장시간 안정성, 2K·10Hz Reference wall-clock 및 AI Active 폐루프는 별도 미수용 항목으로 관리한다. Thor 비교는 장비 사용 가능 이후 진행한다. |
| M13-0 | 저속 비영상 직선과 AI Shadow 곡선의 30초·5분 정상 종료 및 확인된 물리 보호 범위를 부분 수용한다. 15·30분을 위해 연속 경로와 장시간 원본 기록 경로를 실제 CARLA에 통합한다. 속도 변경과 정상 정차 후 재출발도 실제 통합 인수 범위다. [운영 Runtime](../deploy/m13-operating-runtime.md) |
| M13 | Simulation-time 분산 SIL에서 Classical·Learned 폐루프, 유효한 입력을 사용하는 fallback, 공통 입력 상실 보호와 장시간 기능 운행을 각각 검증한다. Wall-clock 운행과 같은 시나리오의 시간 성능은 독립 판정한다. [분산 SIL 범위](../deploy/m13-functional-sil.md) |

M13의 wall-clock 운영에서는 Host 중심 기록으로 Town04 정차·재출발과 AI Shadow 5분을 검증했다. Simulation-time 기능 모드에서는 Learned 추종·감속, 장애물 정차, fallback 및 독립 보호를 검증했다. Town04의 AI Active 5분 후보에서 확인한 속도 목표와 실제 GNSS 공급을 검증한 뒤 15·30분으로 확장한다. UE의 간헐적 wall-clock 물리 실행 공백과 장시간 반복성은 별도로 추적한다. M14의 첫 속도 승인은 센서 사거리, 계획 horizon과 물리 제동거리 검증을 거친다. [기능 시험과 재현](../deploy/m13-functional-sil.md) · [wall-clock 시험](../deploy/m13-host-audit.md)

M13의 다음 AI 인수 범위는 원래 유효기간 안의 연속 장면 인계, Classical과 Learned의 실시간 물리 적용, 정상 정차 및 fallback·보호 재현이다. 짧은 반복에서 이 기준을 확인한 뒤 운행 시간을 확장한다. 4204의 학습 경로 상한은 1.5~2.0m/s였으므로 0.5m/s 운용은 실제 저속 목표와 위험 장면을 포함한 독립 검증이 필요하다. [실시간 후보와 저속 분포](../deploy/m13-active-runtime.md)

후속 100Hz 권한 교체 후보에서 Classical의 실제 이동과 Learned 4302의 첫 실시간 물리 적용을 확인했다. 4302의 5분 기능 SIL에서 정속·감속·정차 유지·재출발을 수용했다. 실시간의 다음 관문은 새 계획을 수용한 뒤 Allocation·Zone에서 물리 적용 구간을 연속으로 덮는 것이다. 직선과 곡선에서 연속 목표 대역과 반복 종료를 확인한 뒤 30초, 5·15·30분 Active로 확장한다. [후속 실측과 수용 범위](../deploy/m13-active-continuity.md)

M13.1에서 직선·곡선 각 30초 반복과 정상 종료를 확인했다. M13.2에서는 실시간 Classical의 감속·정차 유지·재출발과 이후 30초 정속을 수용했다. 5분 실시간 시험은 두 번 모두 보호로 전환됐다. [30초 반복 시험](../deploy/m13-1-classical-repeat.md) · [실시간 임무와 인계 시각](../deploy/m13-2-active-mission.md)

M13.3은 `m132e`의 1881번 요청이 배정 시각과 구동 허가 수신을 기다린 구간을 재현했다. 직전과 같은 명령의 반복을 보류한 27건에서 새 요청의 물리 적용을 확인했다. 재출발 후 30초를 통과했다. 5분 시험은 15.64초에서 정지 범위와 추적을 잃은 물체의 예상 이동 범위가 겹쳐 보호로 전환됐다. [명령 전달 검증](../deploy/m13-3-active-dispatch.md)

M13.4에서 5737번의 기록된 검출과 재현한 깊이를 대조했다. 단발성 검출에 한해 긴 측면의 연속성을 다시 확인하며 검출 전후의 원본을 보존한다. 재출발 후 30.07초는 통과했다. 5분 시험은 198.03초에 중단됐다. 새 계획이 준비됐지만 Controller의 첫 검사는 자세의 센서 시각이 오래돼 거부됐고, 다음 요청은 직전 물리 권한이 끝난 뒤 발행됐다. [실시간 원본과 재현](../deploy/m13-4-side-surface.md)

M13.5에서 6815번 계획의 두 입력 순서를 재현하고 새 시험부터 Controller가 실제로 검사한 자세와 센서 원천을 기록했다. NX에서 먼저 계산된 자세를 물리 원본 도착 시 결합해 단기 재출발 후 30.08초와 정상 종료를 확인했다. 장기 시험은 86.28초에 다음 장면이 6.794ms 늦어 보호가 적용됐다. 7318번의 실시간 측면 구조물 판정은 6개 물리 프레임으로 이어졌다. [자세·영상·정차 전환](../deploy/m13-5-pose-pipeline.md)

M13.6에서 마지막 주행 프레임의 세 P05 원천을 Central이 대조한 뒤 정상 정차로 전환해 30초를 통과했다. Host는 다음 영상 한 쌍의 준비를 직전 응답 대기와 겹쳤다. 이 구성의 5분 시도에서 재출발 후 197.03초까지 유지했다. 자세와 계획의 네이티브 조회를 공유한 후속 회차에서는 2,599건 중 1건의 결정이 10ms 기한을 넘겼다. [물리 적용과 실패 경계](../deploy/m13-6-physical-handoff.md)

M13.7에서 NX의 같은 조회로 네이티브 계획 계산과 자세 전송을 겹치고 Host 자세 송신기의 원본 읽기를 분리했다. 재출발 후 30.070초와 300.090초를 유지했다. 5분 회차에서 공유 조회 4,213건의 결정이 10ms 안에 완료됐고 제어 요청 32,443건의 원천을 4.5ms 관측 창에서 확인했다. 정상 정차·HV-off·EndAck와 양단 종료를 검증했다. [실시간 Active 원본과 판정](../deploy/m13-7-concurrent-planning.md)

M13.8에서 15767번을 포함해 서로 다른 부모 요청이 적용된 1,361프레임을 재생했다. 다음 완전한 묶음의 도착과 원래 권한의 잔여 시간을 반영해 Classical 30초 재시험에서 부모 차이를 0건으로 줄였다. 새 계측에서 자세 전송 지연과 전체 메모리 회수의 겹침을 확인했다. 과거 최대 28.090ms의 원인은 당시 회수 기록이 없어 확정하지 않았다. [실시간 전환과 복귀 원본](../deploy/m13-8-active-handover.md)

M13.9에서 4302 일반 주행의 시간 초과 제안을 Controller 요청과 연결했다. 원래 요청이 직전 제안보다 오래 유효한 경우는 없었다. 10ms마다 판단하되 기존 요청과 계획이 모두 유효하면 이력만 갱신해 같은 12초 시험의 실제 Learned 적용률이 42.57%에서 83.55%로 올랐다. 단독 유지 최장은 3.30초였다. [인계 재생과 네 회차 비교](../deploy/m13-9-learned-handover.md)

M13.10에서 네이티브 응답 처리와 자세 입력을 분리하고 전송 직전 장면을 다시 확인했다. 최종 일반 주행의 4302 적용률은 90.79%였다. 단독 목표 유지시간은 2.74초, 이동 중 전환은 13회였다. 최종 주입에서 Controller는 Classical 응답이 관측되기 전 기존 4302를 선택했다. 다음 슬롯에서 Classical을 선택해 물리 적용까지 18.35~18.82ms가 걸렸다. [명령 인계와 주행 실측](../deploy/m13-10-learned-dispatch.md)

M13.11에서 이전 일반 주행의 IMU 제한 제안 25건을 추적했다. 같은 주기 안에 요청이 있었던 23건 모두 Controller가 타임아웃 결정 전에 계획을 선택했다. 다음 프레임의 자세가 실제로 사용된 경우는 7건이었다. 입력 대기열은 첫 계획 요청까지만 읽고, 원래 시간 한도가 지난 추론은 제출하지 않도록 했다. 최종 일반 주행에서 Learned 단독 목표 속도 유지시간은 3.18초였다. [추론 경과시간과 실제 전환](../deploy/m13-11-learned-timing.md)

M13.12에서 CPU 2를 함께 쓴 회차의 실제 전환 16건을 원래 추론과 대조했다. 14건은 CPU 시간만 보면 남은 시간 안에 들었다. 계획은 CPU 2에 두고 추론을 CPU 7로 옮긴 일반 주행에서 실제 전환은 7회였고 4302 적용률은 93.98%였다. 주입 시험에서 Classical로 전환한 후 4302로 복귀했다. [CPU 시간과 물리 전환 실측](../deploy/m13-12-learned-worker.md)

M13.13에서 Metric 처리와 겹친 원본 조회, RGB 분할 전송, 추론 스레드 배치와 중복 위치 처리를 검증했다. 일반 두 회차에서 4302 단독 12.070초를 확인했다. 30초 재시험에서 차량은 30.260초, 4302 단독은 최장 15.240초였다. 실제 적용률은 99.74%였고 한 번 Classical로 전환했다. [원본 대조와 재현](../deploy/m13-13-learned-continuity.md)

M13.14에서 수신 단계별 지연과 실행 대기를 나눠 측정하고 영상 처리와 원본 PLAN 조회를 묶었다. 이동 중 시간 초과를 주입한 회차에서 Classical 인계와 복귀 후 4302 단독 30.060초, 정상 정차와 엄격 시간 판정을 통과했다. 일반 주행은 24.270초가 최장이었다. [주행별 검증과 원본](../deploy/m13-14-learned-preparation.md)

M13.15에서 이전 명령이 만료된 뒤 2.194ms에 다음 요청이 발행된 경계를 복원했다. 위치와 계획 조회를 묶고 NX 내부에서 Depth를 공유했다. 공유 전후 Metric 처리 p95는 7.386→3.795ms였고 같은 70ms 주기에서 취득부터 물리 적용까지는 약 159ms였다. 일반 주행 7회 중 5회 정상 정차, 4302 단독 최장 28.020초였다. [판정과 원본](../deploy/m13-15-learned-renewal.md)

M13.16에서 Classical 2631→2632와 3647→3648의 송신 순서와 실제 요청을 대조했다. 동일 전력의 가장 이른 만료를 보존하고 복귀 중 직전 두 계획을 재검증한다. 일반 주행 최초로 4302 단독 30.080초를 달성했다. 최종 일반·주입 회차는 모두 정상 종료했으며 단독 유지는 각각 26.740·27.350초였다. 새 Classical 중복 처리 분기는 실제 주행에서 관측되지 않았다. [실측 및 원본 재생](../deploy/m13-16-classical-recovery.md)

M13.17에서 4375·4372번의 이전 슬롯과 장면 승인을 대조했다. 이후 RGB 두 조각의 실행 대기와 CPU 시간을 분리해 측정하고 상단부터 해시를 계산했다. 일반 주행의 최종 복사·검증 p95는 6.640ms에서 4.771·4.578ms로 줄었지만 취득부터 물리 적용까지 p95는 약 159ms였다. 일반 단독 30.080초와 이동 중 주입 후 단독 30.070초를 각각 확인했다. CPU 고정 실험은 보호 전환 후 철회했다. [6회 원본과 판정](../deploy/m13-17-rgb-restore.md)

M13.18에서 `m1317d`의 마지막 두 계획을 같은 입력과 주기로 재생했다. 두 검출의 상단 면과 돌출 기단을 모두 재확인하자 두 결정이 범위 부족에서 승인으로 바뀌었다. 실시간 b에서도 같은 유형을 확인했다. 일반 주행의 4302 단독 30초는 3/4회, 주입 후에는 1/1회 통과했다. 최종 구성 일반 두 회차는 17.240·30.070초였다. `m1317c`의 2226번과 이번 인계 시간 초과 다섯 건에서 새 Metric 완료가 직전 슬롯을 놓쳤다. [실측과 재현](../deploy/m13-18-divider-planning.md)

M13.19에서 새로 계측한 1991번 상단 RGB 복원 21.821ms 중 17.820ms가 실행 대기였다. 영상 검사와 GPU 입력 준비를 병행하고 검출 후처리를 줄였다. 최종 일반 두 번은 4302 적용률 100%로 단독 30.080·30.070초, 주입 회차는 두 번 복귀 후 단독 30.070초였다. 취득부터 첫 물리 적용까지는 p95 약 159ms였다. [6회 실측과 인계 재생](../deploy/m13-19-camera-scheduling.md)

M13.20에서 M13.19 c 미할당 1,089건 중 743건이 중복 명령 직후의 보류 조건에 들어왔다. d 2865번의 Host 수신과 UE 수신을 구분하고, 정상 주행 중 선택 직전에 이미 공개된 출력을 순서대로 처리했다. 수정 후 5회에서 모든 요청이 할당됐고 UE 수정 후 세 회차의 부모 불일치는 없었다. e에서 영상 지연과 위치 입력 불충족으로 두 번 Classical로 전환했다. [실시간 6회와 원본 재생](../deploy/m13-20-controller-handover.md)

M13.21에서는 Host 원본 해시와 압축을 병행하고 NX의 Plant 영수증 수신을 위치 조회에서 분리했다. 종료 시 미결 시계 교환을 먼저 마치도록 수정했다. 최종 g는 4302 단독 24.030초, 차량 30.260초였다. [실측과 보호·종료 실패 분석](../deploy/m13-21-input-pipeline.md)

[M13.22](../deploy/m13-22-pose-delivery.md)에서 물리 정산과 자세 송신을 직접 연결하고 원장과 전량 대조했다. 5분 진입 전 두 차례 4302 단독 30초를 확인했다. 5분 시도에서는 다음 자세가 먼저 계획에 들어가고 다음 슬롯에서 장면이 바뀌면서 117.420초 유지 후 보호 정지했다. 입력 순서를 수정한 뒤 Host와 NX에서 위치 추정과 선택을 재생했다. 실시간 재시험은 차량 30.280초, 단독 27.810초였다.

[M13.23](../deploy/m13-23-active-continuity.md)부터 유효한 Classical 인계 후 동일 모델로 복귀한 구간도 실제 연속 제어에 포함한다. 4302 단독 운행은 별도로 기록한다. 기존 30초 시험은 연속 제어 6/6, 단독 2/6이었다. 5분 시도 세 건은 106.180초, 179.610초, 51.950초에 그쳤다. 두 가지 자세 중복 경로와 RGB 수신 처리를 수정한 뒤 30.070초 연속 제어, 4302 적용률 99.20%, 정상 정차와 양단 종료를 확인했다.

[M13.24](../deploy/m13-24-active-endurance.md)에서 Classical은 감속·정차 후 재출발해 5분, 4302는 이동 중 Classical 전환과 복귀 7회를 포함해 5분을 완료했다. 공통 IMU 중단과 Plant 연결 단절을 각각 실제 4302 주행 중 주입했다. 두 경우 모두 보호 선택 후 제동압 1MPa에 230ms 안에 도달했다. 연결 단절 시 Plant 감시 기록과 조향 종료 확인이 남았다.

15분에서 가장 오래 달린 회차는 497.680초에 Host 물리 처리가 늦어 보호로 전환했다. 마지막 회차에서는 수신 경계를 넘긴 자세를 건너뛴 뒤 복귀 중인 Classical 계획이 거부됐다. 다음 시험은 이 두 조건을 분리한다.

1. 늦은 물리 수신 직후에도 앞선 주기는 비워 두고 다음 두 주기에 서로 다른 실제 자세가 쓰이는지 확인한다. 재생에서 확인한 Classical 승인이 실제 Controller 요청과 세 역할 P05까지 이어지는지 추적한다.
2. 경로 약 250m에서 관측한 Host 처리 지연과 권한 만료를 함께 대조한다. 준비 촬영을 켠 두 회차는 이 위치에 도달하지 못했다. 촬영 효과는 아직 미확인이다.
3. 목표 속도 연속 15분과 정상 종료를 함께 확인한 뒤 30분으로 확장한다. 960×576 실시간 정지 차량·보행자 대응, 선행차 추종 오차, 단절 후 종료 증거와 ARM64 운영 인수 3건은 별도로 검증한다.

M8은 모델/코드 동등성과 차량 성능을 따로 판정한다. AI는 trajectory/target speed/risk를
제안하고 safety 검사·Classical Controller를 거친다. Actuator를 직접 제어하지 않는다.
Compute 비교는 같은 scenario/seed·요구·sensor/model/precision·SW revision을 먼저 고정한다.

M11-3은 [MetricScene](interfaces/metric-world-model.md)과 현재 pose를 받아 Classical
경로와 공통 계획 검증을 연결한다. M11-4는 고정 Teacher와 분리된 데이터로 학습·독립 평가·ONNX
shadow를 완료했다. M11-5는 실제 Learned 사용, Classical 전환, 보호 정차를 감사했다.
단계별 실행은 simulation-time으로 판정한다.
[M11 기능 검증 계획](test-plan/m11-functional-protocol.md)

## Open M0 Decisions

기존 TBD ID를 유지한다. 최종 결정 책임은 학습자(project owner)에게 있고 역할 표시는 담당 분야다.
부분 결정은 해당 Host/모델 범위에만 유효하다. 후속 수치·도구·Target 선택까지 CLOSED로 올리지 않는다.

| ID | 결정할 내용 / 담당 | 결정 시점·현재 경계 |
| --- | --- | --- |
| TBD-01 | CAN layout·scaling·Data ID·sequence / 통신 | M1 Host DBC/P05 구현됨. Wire/schema 변경 시 재검증 |
| TBD-02 | 차체·차륜 geometry, 단위·부호·actuation mapping / 모델·interface | M6 모델과 M7 V1 선택됨. 실제 차량 calibration·다른 blueprint는 후속 |
| TBD-03 | actuator 응답·보호·저속 hold·물리 오차 / plant | M6 fixture·M7 가상 EV 범위 결정. OEM·전체 ODD 수용은 별도 |
| TBD-04 | clock·freshness·job/monitor deadline·측정 / timing | M7 기능은 simulation domain 수용(ADR-0065). 기존 CARLA wall5-hv50-v1과 기본 시간 계약을 보존한다. M12 `bounded-v1`은 2ms 실행 기회·4ms 목표와 10ms 제어·8ms 감시 공백을 구분하는 저속 SIL 후보로 검증했다. 전체 wall 운용과 차량 Target은 미수용이다. [ADR-0131](archive/design-decisions.md#adr-0131) |
| TBD-05 | middleware·격리·bridge/discovery / 통신 | Host vSomeIP 3.7.6 검증, DDS 제어 gate CLOSED. NX는 같은 vSomeIP와 CAN/P05를 우선 검증하고 Host–NX는 독립 영상·제어/Actual·telemetry 연결을 사용한다. |
| TBD-06 | 배분·충돌/가용성·local protection·DEGRADED / 차량 제어 | M4 component와 M8 고정 fixture의 회생/마찰 전환·차량 응답 검증. 전체 Reference·Target envelope는 후속 |
| TBD-07 | CARLA/UE/client·map/route·tick·fidelity / simulation | 고정 source/Town03/V1의 simulation 기능 수용. 비영상 wall5ms는 제한 검증;영상·서버 종료·전체 renderer 안정성 OPEN; M8 고정 S01/S02/S03 경로 적합성 검증 |
| TBD-08 | DTC code·debounce·persistence·clear / diagnostics | [계약](interfaces/diagnostics.md)과 실제 monitor·전달·유한 부하·simulation10ms 기능 [M9 기술 검증](test-plan/evidence/m9_followup/README.md) 완료; 학습자 최종 수용·wall/Target·무제한 보존 별도 |
| TBD-09 | Jetson board/RAM·platform stack·모델/workload·측정 / compute·AI | [M10 Host 모델·hash·FP32 CPU/CUDA·camera fixture](interfaces/perception.md)와 wall 측정 고정; 6개 클래스 품질·이전 5분 측정 완료. wall-clock 정상 정차·전체 실시간 수용 및 독립 보드 비교는 M12 |
| TBD-10 | perception/planner shape·history·risk·fallback / AI·safety | [M11 Host 기능 설계](architecture/m11-planning.md)에서 tensor·trajectory·시간·전환을 정의했다. 지정 조건의 Learned 권한·fallback과 F04 기능을 수용했다. Target 성능은 M12에서 측정한다. [M11-5 최종 실측](test-plan/evidence/m11_following_v1/README.md) |
| TBD-11 | compiler/CI·도구·license, 제어 tuning·transition·반복 / toolchain·control | Host C++17/core·C++20/SOME-IP 사용. S03 v1 구동 포화 FAIL 보존; v2 startup20s/감속6s 고정. 추진 포화 feedback·관성 필요조건 검증; [제동 피드백 v3의 component/입력 재생·새 S03](test-plan/evidence/milestone-followup/README.md) 검증; BMS 가용력 adapter·native governor/보호 연결 및 실제 CARLA 속도 두 조건 검증; 온라인 저항 추정·전체 ODD와 추가 toolchain 변경은 후속 검증 |
| TBD-12 | 전원 sequence·INIT/permission·shutdown/복구 / vehicle management | M6 startup/RunLease/stop/HV-off 검증. 실차 LV/충전/Target 반응은 후속 |
| TBD-13 | battery/thermal·limits·efficiency·energy 오차 / 모델 | M6 계수·M7 단일 EV work 정산 사용. Chemistry/OEM 적합성은 미결정 |
| TBD-14 | BMS/EV wire·원천/dependency·hop budget / interface·timing | Host P05·receiver·원천 전달 검증. 다른 kernel/Target clock은 후속 |
| TBD-15 | Central–Zone schema/QoS·queue·INIT/rejoin·배치 / architecture·통신 | Front/Rear·8-role·owner-wire·SOME/IP 한정 결정. Target/system TC 후속 |
| TBD-16 | MBD 도구·solver/sample·공통 vector·numeric tolerance·generator / model·control | M6 Python/binary64 MIL·M8 수작업 C++ 동등성·SimpleVehicle 폐루프 검증. [CARLA 저속 simulation-time 연결](test-plan/carla-speed-protocol.md) 검증. [단일 곡선30km/h](test-plan/evidence/m8_route/README.md)와 [S01/S03 고정 fixture](test-plan/evidence/m8_reference/README.md) 검증; M8 제어기 기능 범위 종료; 전체 Reference·선택적 생성 도구 후속 |

M6에서 결정된 수치·소유권과 후속 gate의 상세 구분은 [M6 검토](archive/milestone-reviews.md#m6)에 있다.
수치 변경은 이전/새 값·이유·영향 requirement/ICD/profile/test·결과를 함께 기록한다.
문서/YAML의 `TBD`·`null`을 0·default·disabled로 해석하지 않는다.


## M12 검증 순서

M12-0의 보드·네트워크 실측과 설계를 바탕으로 M12-1 native·모델 검증, M12-2 분산
폐루프, M12-3 동일 2K·10Hz 실측, M12-4 병목 최적화, M12-5 실시간·고장 수용을 진행한다.
15–20km/h 주행과 영상 주기 향상은 Reference 검증 이후 별도 조건으로 관리한다.
[단계별 구현과 종료 기준](../deploy/m12-0-orin-nx.md#m12-단계별-구현과-종료-기준) · [배포·측정 안내](../deploy/README.md) · [기존 M10 원본](archive/m10-wall-clock-history.md)
