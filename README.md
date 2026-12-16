# StrataDrive

**Central–Zone–Leaf Vehicle Software Architecture & Software-in-the-Loop Validation**

C++ · Python · SOME/IP · SocketCAN/vCAN · CARLA · SIL

StrataDrive는 Central → Front/Rear Zone → Leaf ECU 구조의 차량 소프트웨어를 Host 환경에서
구현하고 검증하는 프로젝트다. 통신·세션, 액추에이터·EV 모델과 CARLA를 연결해 차량 제어,
상태 감시와 고장 대응을 시험한다.

ECU의 판단과 외부 물리 모델을 분리하고, 명령이 실제 모델 응답으로 이어지는 과정과
통신 손실·오래된 입력·실행 지연에 대한 반응을 확인하는 데 초점을 둔다.
요구사항부터 인터페이스, 시험, 실행 증거까지 연결해 검증 조건과 한계를 기록한다.

**M11 시뮬레이션 시간 기능 통합은 완료했고, M12 Orin NX 통합은 부분 수용 상태입니다.**
Host–Orin NX–CARLA에서 분산 제어와 실제 물리 보호를 확인했습니다. M13-0 운영 후보는 0.5m/s 비영상 직선과 960×576 AI Shadow 곡선의 5분 주행·정차·HV-off·EndAck 및 양단 종료를 각각 통과했습니다. 같은 실행물의 반복 운용과 15·30분 범위는 추가 인수 항목입니다. [M13-0 운영 Runtime](deploy/m13-operating-runtime.md) · [M12 인수 결과](deploy/m12-runtime-qualification.md) · [프로젝트 상태](docs/project-status.md)

Host 중심 기록에서 Town04의 감속·정차 유지·재출발과 카메라·AI Shadow 5분 운영 인수를 확인했습니다. Simulation-time 분산 SIL에서는 Metric Classical 직선주행, Learned 곡선·선행차 감속 대응과 장애물 정차를 실제 CARLA에서 확인했습니다. 5분 AI Active 기능 후보는 속도 품질과 GNSS 이상치 후의 연속성에서 미수용이며 영상 15·30분 wall-clock 운행도 남아 있습니다. [분산 SIL 기능 검증](deploy/m13-functional-sil.md) · [Host 종료 감사와 wall-clock 결과](deploy/m13-host-audit.md)

M13 후속 20Hz GNSS 곡선 실측에서 Host NVMe에 EV 원장을 두면 기능 SIL의 RTF가 0.0313에서 0.0517로 개선됐습니다. Town04 Classical 60초 시험에서는 0.5m/s 정속, 감속, 정차 유지와 재출발을 확인했습니다. 실시간 AI 후보는 별도 Central·Zone·Leaf에서 승인된 Planner 요청과 CARLA에 적용된 P05 명령을 대조합니다. [저속 제어와 실시간 AI 실측](deploy/m13-active-runtime.md)

M13 후속은 `aim13c7`의 권한 인계를 원본으로 재생하고 100Hz 제어 슬롯에서 새 계획을 받는 구성을 시험했습니다. 저속 GRU 4302는 Town04 5분 기능 SIL에서 정속·감속·정차 유지·재출발을 완료했고 실시간 P05 3개 프레임에 적용됐습니다. Classical과 Learned의 실시간 연속 주행은 부분 수용 상태입니다. [권한 인계, 모델 비교와 운행 판정](deploy/m13-active-continuity.md)

M13.1에서 Host–Orin NX–CARLA 실시간 Classical 주행을 직선과 곡선 각각 두 번씩 검증했습니다. 실제 차체 속도 0.45~0.55m/s를 직선에서 30.08초·30.09초, 곡선에서 두 번 모두 30.07초 유지했습니다. 네 회차 모두 보호 전환 없이 정상 정차·HV-off·EndAck와 양단 종료를 확인했습니다. [반복 주행과 원본 시각 검증](deploy/m13-1-classical-repeat.md)

M13.2에서 실시간 Classical로 0.5m/s 정속, 0.3m/s 감속, 정차 유지, 재출발과 이후 30.07초 정속을 확인했습니다. 5분 시험 두 번은 재출발 후 각각 61.70초와 26.02초에서 목표 대역 유지가 끊겨 미통과입니다. 마지막 회차에서 새 계획의 세 명령과 Actual이 함께 도착한 시각은 기존 권한의 Host 만료 상한보다 0.116ms 늦었습니다. [실시간 임무와 보호 전환 분석](deploy/m13-2-active-mission.md)

M13.3에서는 같은 요청의 명령을 다시 보내도 만료 시각이 그대로일 때, 이미 시작된 배정 작업을 다음 Controller 요청에 쓸 수 있도록 바꿨습니다. 두 시험에서 이 조건에 해당한 27건 모두 조향·제동·구동 명령이 같은 물리 프레임에 적용됐습니다. 재출발 후 30.07초 주행과 정상 종료를 확인했습니다. 5분 시험은 재출발 후 15.64초에 추적이 끊긴 물체의 예상 이동 범위가 정지 범위와 겹쳐 보호로 전환됐습니다. [명령 전달과 보호 원인 재현](deploy/m13-3-active-dispatch.md)

M13.4에서는 차량으로 한 번 검출된 물체가 긴 측면 구조물인지 깊이 영상으로 다시 확인합니다. 실시간 Classical은 재출발 후 30.07초와 정상 종료를 통과했습니다. 5분 시험에서는 198.03초 동안 목표 속도를 유지한 뒤 위치 추정치가 신선도 검사를 통과하지 못한 제어 주기에서 명령 인계가 끊겼습니다. 이 시험에서 새 측면 판정이 발동한 사례는 없었습니다. [영상 재현과 제어 인계 분석](deploy/m13-4-side-surface.md)

M13.5에서는 NX가 먼저 계산한 자세를 해당 프레임의 물리 원본이 도착할 때 바로 전달합니다. 이 순서에서 전달 완료까지 p95가 2.097ms에서 0.392ms로 줄었습니다. 실시간 Classical은 재출발 후 30.08초 유지와 정상 종료를 통과했습니다. 5분 시험은 86.28초에 새 장면이 늦어 보호로 전환됐고, 별도 단기 시험에서는 정차 전환 중 명령 원천 불일치가 확인됐습니다. [자세 전달과 장면 교체 실측](deploy/m13-5-pose-pipeline.md)

M13.6에서는 Host가 실제 적용한 조향·제동·구동 P05 원천을 Central이 확인한 뒤 정상 정차를 요청합니다. 실시간 Classical은 재출발 후 30.07초 유지와 정차·HV-off·EndAck를 통과했습니다. 다음 영상 한 쌍의 준비를 앞당긴 구성에서 최장 197.03초를 기록했습니다. 마지막 시험에서는 NX의 계획 결정이 10ms 기한을 0.393ms 넘겨 보호 정차했습니다. [정차 인계와 6회 실측](deploy/m13-6-physical-handoff.md)

**M13.7에서 실시간 Classical Active 5분을 확인했습니다.** Host–Orin NX–CARLA에서 감속과 정차 유지 후 재출발해 0.45~0.55m/s를 300.090초 연속 유지하고 이 구간에서 150.152m를 이동했습니다. 보호 전환과 만료 명령 적용은 0건이었고 정상 정차·HV-off·EndAck와 양단 종료를 확인했습니다. 목표 구간 30,010프레임 중 403개에서는 서로 인접한 두 계획이 역할별로 나뉘어 적용됐습니다. Learned의 실시간 연속 주행과 15·30분 시험은 남아 있습니다. [계획 계산과 자세 전송, 물리 적용 실측](deploy/m13-7-concurrent-planning.md)

**M13.8에서 실시간 Learned 4302의 주행 중 전환과 복귀를 확인했습니다.** 0.222m/s에서 시간 초과를 한 번 주입하자 8.41~8.96ms 뒤 세 역할 모두에 Classical이 적용됐고 약 330ms 뒤 4302로 복귀했습니다. 일반 시험의 실제 Learned 적용률은 44.60%였고 단독 목표 속도 유지시간은 0.210초로 기준에 못 미쳤습니다. Classical 재출발 후 30.070초 동안 3,008프레임 모두에서 조향·제동·구동이 같은 요청을 적용했습니다. [주행·전환 판정과 재현](deploy/m13-8-active-handover.md) · [실측 JSON](deploy/m13-8-active-handover.json)

**M13.9 실시간 Learned 4302의 실제 적용률은 최고 83.55%였습니다.** 같은 12초 목표에서 매번 추론한 회차 대비 이동 중 Classical 전환은 39회에서 9회로 줄었습니다. 차량은 목표 대역을 12.29초 유지했고 4302 단독 최장은 3.30초로 기준에 미달했습니다. [네 회차의 물리 적용과 IMU 도착 시각](deploy/m13-9-learned-handover.md)

**M13.10 일반 주행에서 Learned 4302의 물리 적용률은 90.79%였습니다.** 차량은 목표 속도를 12.28초 유지했지만 4302 단독 최장은 2.74초로 이전 3.30초보다 짧았습니다. 주행 중 시간 초과를 주입한 최종 시험에서 18.35~18.82ms 뒤 Classical이 적용됐고 150.00ms 뒤 4302로 복귀했습니다. [보호 정차 원인과 7회 실측](deploy/m13-10-learned-dispatch.md) · [실측 JSON](deploy/m13-10-learned-dispatch.json)

**M13.11에서 대기 한도가 지난 추론을 제출하기 전에 걸렀습니다.** 최종 일반 주행은 6건, 장애 주입 주행은 9건을 생략했습니다. 일반 주행의 4302 적용률은 88.43%, 단독 목표 속도 유지는 최장 3.18초로 12초에 못 미쳤습니다. 주행 중 시간 초과를 주입하면 8.50~8.95ms 뒤 Classical로 전환됐고 129.98ms 뒤 4302로 복귀했습니다. [Controller 선택과 지연 추적](deploy/m13-11-learned-timing.md) · [실측 JSON](deploy/m13-11-learned-timing.json)

**M13.12 일반 주행에서 4302를 2,191프레임 중 2,059프레임에 적용했습니다.** 계획은 CPU 2에 유지하고 추론 작업자를 CPU 7로 옮긴 회차에서 적용률은 86.79%에서 93.98%로 올랐고 이동 중 Classical 전환은 16회에서 7회로 줄었습니다. 단독 목표 속도 유지는 일반 4.30초, 시간 초과 주입 7.35초로 12초 기준에 미달했습니다. 주입 뒤 8.21~8.72ms에 Classical이 적용되고 360.01ms 뒤 4302가 복귀했습니다. [작업자 시간과 실제 전환](deploy/m13-12-learned-worker.md) · [실측 JSON](deploy/m13-12-learned-worker.json)

**M13.13에서 Learned 4302가 목표 속도 대역을 단독으로 12.070초 유지했습니다.** 30초 재시험에서 차량은 30.260초를 유지하고 정상 정차했습니다. 4302는 4,266프레임 중 4,255프레임에 적용됐습니다. 중간에 110ms 동안 Classical로 전환해 4302 단독 최장은 15.240초였습니다. [입력 처리와 실시간 판정](deploy/m13-13-learned-continuity.md) · [실측 JSON](deploy/m13-13-learned-continuity.json)

**M13.14에서 이동 중 시간 초과를 주입한 뒤 Learned 4302가 목표 속도 대역을 단독으로 30.060초 유지했습니다.** Classical이 8.33~8.80ms에 실제 제어를 이어받았고 약 120ms 후 4302로 복귀했습니다. 이 회차는 정상 정차와 엄격 시간 판정을 통과했습니다. 주입 없는 일반 주행의 단독 최장은 24.270초였고, 세 회차가 보호로 전환돼 30초 반복 검증은 남아 있습니다. [원본 분석과 재현](deploy/m13-14-learned-preparation.md) · [실측 JSON](deploy/m13-14-learned-preparation.json)

**M13.15 일반 주행 7회 중 5회에서 목표 속도를 30초 유지하고 정상 정차했습니다.** Learned 4302가 세 역할을 모두 맡은 최장 시간은 28.020초였습니다. 마지막 회차는 4302를 2,495프레임 중 2,483프레임에 적용했지만 Classical 전환 중 위치가 중복돼 보호로 종료했습니다. 만료된 명령이 적용된 경우는 8회 전체에서 0건이었습니다. [명령 인계와 실측 결과](deploy/m13-15-learned-renewal.md) · [실측 JSON](deploy/m13-15-learned-renewal.json)

**M13.16 일반 주행에서 Learned 4302가 처음으로 목표 속도 대역을 단독 30.080초 유지했습니다.** 이때 4,246개 Active 물리 프레임에 모두 4302가 적용됐습니다. 최종 배포본은 일반 주행 99.69%, 시간 초과 주입 99.43%로 모두 정상 정차했습니다. 단독 유지는 각각 26.740초와 27.350초여서 30초 반복 검증이 남아 있습니다. [실시간 주행과 Classical 복귀](deploy/m13-16-classical-recovery.md) · [실측 JSON](deploy/m13-16-classical-recovery.json)

**M13.17에서 Learned 4302가 일반 주행 30.080초, 이동 중 시간 초과를 주입하고 복귀한 뒤 30.070초 동안 목표 속도 대역을 단독 유지했습니다.** 최종 주입 회차는 9.790~10.470ms에 Classical 명령이 실제 적용됐고 118.581ms 뒤 4302로 복귀했습니다. 일반 주행 4회와 주입 2회 중 4회가 정상 종료했습니다. 연속 검출 뒤 추적 상실과 CPU 고정 실험에서 각각 한 번 보호로 전환됐습니다. CPU 고정은 철회했습니다. [6회 실측과 재현](deploy/m13-17-rgb-restore.md)

**M13.18에서 같은 최종 구성으로 Learned 4302가 일반 30.070초, 주행 중 시간 초과에서 복귀한 뒤 30.080초 동안 목표 속도 대역을 단독 유지했습니다.** 최종 구성의 다른 일반 회차는 17.240초에 그쳤습니다. 이전 보호 정차와 같은 두 차례 연속 검출을 실시간으로 확인하고 정상 정차했습니다. 공유 메모리 직접 복원으로 인계 시간은 줄었지만 영상 취득부터 물리 적용까지는 p95 약 159ms였습니다. [5회 실측과 재현](deploy/m13-18-divider-planning.md) · [실측 JSON](deploy/m13-18-divider-planning.json)

**M13.19 최종 설정에서 Learned 4302가 일반 주행 두 번 연속 목표 속도를 단독으로 30.080초와 30.070초 유지했습니다.** 두 회차의 Active 물리 프레임 8,509개 모두 4302가 담당했습니다. 영상 검사와 CUDA 입력 준비를 병행하고 후처리를 단축했습니다. 첫 물리 적용까지는 p95 약 159ms였고, 한 프레임에서 같은 계획의 서로 다른 Controller 요청이 섞였습니다. 이동 중 시간 초과를 주입한 회차는 두 번의 Classical 전환과 복귀를 거쳐 30.070초를 유지했습니다. [6회 실측과 재현](deploy/m13-19-camera-scheduling.md) · [실측 JSON](deploy/m13-19-camera-scheduling.json)

**M13.20에서 Controller 인계를 수정한 뒤 5회 주행의 요청 21,185건이 모두 할당됐습니다.** UE 선택 직전까지 보완한 세 회차에서는 정상 물리 13,585프레임 모두 조향·제동·구동의 부모 요청이 일치했습니다. 세 번 모두 0.5m/s 목표 대역을 30초 넘게 달렸고, 4302 단독으로는 두 번 통과했습니다. 나머지 한 번은 Classical로 두 차례 전환하고 물리 주기 하나를 건너뛰었습니다. [실측과 재현 절차](deploy/m13-20-controller-handover.md)

**M13.21 최종 주행에서 차량은 목표 속도를 30.260초 유지했고, 4302의 단독 유지는 24.030초였습니다.** 주행 4,216프레임 중 4,195개(99.50%)에 4302가 적용됐습니다. 두 번 Classical로 전환한 뒤 복귀했고 엄격 시간과 정상 정차를 통과했습니다. 영상 콜백부터 송신까지 p95는 7.08ms에서 5.28~5.44ms로 줄었습니다. 별도 회차의 보호와 종료 시계 불일치도 기록했습니다. [실시간 SIL 5회와 남은 지연](deploy/m13-21-input-pipeline.md)

**M13.22에서 4302가 두 번 연속 목표 속도를 단독으로 30초 이상 유지했습니다.** 이어진 5분 시험에서는 117.420초를 유지한 뒤 장면 변경과 자세 중복이 겹쳐 보호 정지했습니다. 입력 순서를 수정하고 양쪽 장비에서 원본을 재생해 중복이 사라진 것을 확인했습니다. 수정 후 실시간 재시험은 차량 30.280초, 4302 단독 27.810초였습니다. [7회 실측과 보호 응답](deploy/m13-22-pose-delivery.md)

**M13.23에서 실제 제어 연속성과 4302 단독 운행을 따로 판정했습니다.** 이전 30초 실측 여섯 건은 제어 연속성 6/6, 단독 운행 2/6이었습니다. 최종 수정본은 곡선에서 30.070초 동안 제어를 유지하고 세 번의 Classical 인계 후 모두 4302로 복귀했습니다. 4302 단독 최장은 21.690초였습니다. 앞선 5분 시도 세 건은 모두 보호 정차해 미통과입니다. [판정 기준과 실측](deploy/m13-23-active-continuity.md)

**M13.24에서 Classical과 Learned 4302가 모두 실시간 Active 5분을 통과했습니다.** Town04_Opt의 0.5m/s 곡선에서 Classical은 감속·정차·재출발 뒤 300.070초, Learned는 Classical 인계를 포함해 300.070초를 유지했습니다. 4302의 실제 물리 적용률은 99.73%였고 이동 중 전환 7회 모두 복귀했습니다. 두 시험 모두 보호 전환과 만료 명령 적용 없이 정상 종료했습니다. [장시간 운행과 입력 상실 검증](deploy/m13-24-active-endurance.md)

15분 시험의 최장 연속 주행은 497.680초였습니다. 마지막 시험은 312.440초에 그쳤습니다. 보호 정차 시간은 제외했습니다. 늦게 도착한 자세를 다음 주기에 순서대로 사용하는 수정은 원본 재생까지 검증했습니다. 15분은 미통과, 30분은 미검증입니다. [시험별 판정과 재현 자료](deploy/m13-24-active-endurance.json)

## 아키텍처

아래 그림은 공통 ECU 책임과 CARLA 연동의 논리적 데이터 경로다.
SOME/IP 분산 통신 시험과 CARLA 기능 시험의 실행 구성은 그림 아래에 구분했다.

```mermaid
flowchart TB
  C["Central<br/>Allocation · Session<br/>Feedback"]
  subgraph F["Front"]
    FZ["Front Zone"]
    FL["Leaf ECU<br/>Steering · Brake"]
    FZ <-->|"CAN/P05<br/>Command / Actual"| FL
  end
  subgraph R["Rear"]
    RZ["Rear Zone"]
    RL["Leaf ECU<br/>Drive · BMS<br/>Power"]
    RZ <-->|"CAN/P05<br/>Command / Actual"| RL
  end
  C <-->|"Command / Status<br/>Session"| FZ
  C <-->|"Command / Status<br/>Session"| RZ
  FL <-->|"Actuation / Sensor"| P["SIL plant<br/>Actuator · Power<br/>Battery"]
  RL <-->|"Actuation / Sensor"| P
  C -->|"Validated Actual"| A["CARLA adapter"]
  A <-->|"Actuation / Observation"| V["CARLA<br/>Vehicle · Wheels"]
  A -->|"Wheel data / Work"| P
  V -->|"RGB / Depth · GNSS / IMU"| I["D-FINE-M960 · metric scene · EKF"]
  I --> P11["20 Hz Classical / GRU 4204<br/>PlanGate · Safety Supervisor"]
  P11 --> M8["50 Hz Controller"]
  M8 --> C
```

Central은 차량 전체 요구를 배분하고, Zone은 담당 명령과 상태를 검증·전달한다.
Leaf는 제어 목표와 로컬 보호를 판단하고 물리 모델의 응답을 Actual로 보고한다.
Front의 Brake는 차량 전체의 마찰제동을 담당한다.

| 실행 구성 | 연결과 물리 모델 |
| --- | --- |
| SOME/IP Host SIL | Central/Front/Rear를 별도 프로세스로 실행하고 실제 IP로 통신한다. 각 Zone과 담당 Leaf는 같은 프로세스에 있으며, 별도 물리 프로세스가 액추에이터·SimpleVehicle·EV 모델을 실행한다. |
| CARLA 기능 시험 | Native 시험 실행기 안의 ECU owner와 로컬 전달 경로를 사용한다. Zone·Central을 거쳐 검증한 Actual을 단일 adapter로 적용하고, CARLA의 차량 운동과 native 액추에이터·EV 모델을 연결한다. |

CARLA에서 관측한 물리 work는 단일 EV 모델에서 에너지로 정산한다.
M11 CARLA 시험은 RGB·Depth 기반 metric scene과 EKF pose를 계획·제어에 사용한다.

Central–Zone 통신에는 기존 세션·입력 유효성·보호 계약을 유지하면서 Host 기능 시험을 거친
vSomeIP 기반 SOME/IP 경로를 채택했다. [통신 선택 기록](docs/archive/design-decisions.md#adr-0062)과
[아키텍처 상세](docs/architecture/README.md)에서 실행·배포 경계를 확인할 수 있다.

## 핵심 구현

| 영역 | 구현 내용 | 코드 |
| --- | --- | --- |
| 차량 조정·분산 통신 | Central의 요구 배분·전원·주행 권한 관리, SOME/IP 명령·상태 전달, CAN/P05 메시지 검증과 세션 재가입 | [central](central/) · [zone](zone/) · [interfaces](interfaces/) |
| 실행 감시·로컬 보호 | 입력의 원래 취득 시각과 만료 시각 보존, 통신 손실·잘못된 입력 거부, 제어 주기와 독립된 실행 감시 | [vecu](vecu/) · [simulation](simulation/) |
| 물리 모델·차량 제어 | 액추에이터 지연·포화, 전원·배터리·회생 모델, C++ 속도·경로 제어, Python 모델과의 동등성 검사 | [simulation](simulation/) · [models/longitudinal](models/longitudinal/) · [lateral](central/lateral/) · [longitudinal](central/longitudinal/) |
| 고장 진단·복구 | 고장 검출·보호·실제 응답의 인과관계 기록, DTC 수명주기, 명시적 해제와 재기동 후 이력 보존 | [central/diagnostics](central/diagnostics/) |
| Host 영상 인지 | 사전학습 모델의 RGB 객체 검출·영상 좌표 tracking, 비동기 수신·만료 검사, 정답 데이터와 분리한 품질 평가 | [physical_ai/perception](physical_ai/perception/) · [central/perception](central/perception/) |
| 위치 추정·주행 계획 | EKF pose, RGB·Depth metric scene, Classical·Learned 후보 및 공통 계획 게이트 | [central/vehicle_state](central/vehicle_state/) · [central/world_model](central/world_model/) · [central/planning](central/planning/) · [central/safety](central/safety/) |

## 검증 범위

기능 구현, 지정 조건의 시험 통과, 전체 시스템 수용을 구분한다.
아래 근거는 각 시험의 설정·시간·고장 조건에 한정된다.

| 영역 | 확인한 범위 | 근거 |
| --- | --- | --- |
| 통신·세션 | Central/Front/Rear 3개 프로세스의 SOME/IP, 세션·권한·Actual 전달과 재가입을 지정 Host FIFO 조건에서 검증 | [통신 시험](docs/test-plan/evidence/m5_someip_rear_adapter/README.md) |
| 모델·제어 | Host SIL·독립 Python 모델, C++ 제어기 동등성과 고정 속도·경로·정지 시험 | [물리 응답](docs/test-plan/evidence/m6_physical_response/README.md) · [제어 검증](docs/test-plan/evidence/m8_closeout/README.md) |
| CARLA 통합 | 시뮬레이션 시간 기준으로 연속 주행·영상 수신·보호·고장 조건과 Actual 적용·EV 정산 검증 | [통합 시험](docs/test-plan/evidence/m7_carla_integrated/simulation-time/README.md) |
| 진단·복구 | 유한 Host 부하·서비스 시험과 시뮬레이션 10ms 조건의 고장→보호→차량 응답·진단 기록 검증 | [진단 검증](docs/test-plan/evidence/m9_followup/README.md) |
| Learned 폐루프 | 4204 F04 두 seed의 속도 차 MAE 0.061·0.135m/s, Learned 실제 사용 99.51%, 보호 전환 0건 | [M11-5 F04 마감](docs/test-plan/evidence/m11_following_v1/README.md) |

M12에서는 동일 Reference를 Orin NX에 먼저 배포하고 실시간 동작을 측정한다.
Thor 배포와 비교는 장비 사용 가능 이후 진행한다.

Reference 운행 조건(ODD)은 맑은 낮·포장도로·단일 ego·직선/완만한 곡선·0–40km/h다.
현재 고정 시험의 통과가 이 조건 전체나 실차·Target에서의 동작을 보장하지는 않는다.
단계별 판정은 [프로젝트 상태](docs/project-status.md), 향후 계획은 [로드맵](docs/roadmap.md)을 따른다.

## 시작하기

Host 개발은 Linux, C++17, CMake 3.20 이상과 GoogleTest 1.11.0을 사용한다.
저장소 루트에서 실행한다.

```sh
cmake --preset host-test
cmake --build build/host-test --parallel 2
ctest --test-dir build/host-test --output-on-failure
./build/host-test/actuator_demo ev-power normal
```

위 명령은 core 빌드·테스트와 모델 예제를 실행한다. SOME/IP SDK, CARLA 서버와 인지 모델은
별도로 준비한다. CARLA 연동은 프로젝트의 고정 source build와 NoDrive 확장을 사용한다.

- 개념·코드·예제 따라가기: [학습 안내](docs/learning/README.md)
- CARLA 환경과 제어 시험 실행: [CARLA 실행 안내](docs/carla-guide.md)
- 모델 추론·객체 평가·부하 시험: [영상 인지 안내](docs/perception-guide.md)

실험 설정·결과 요약·핵심 로그·대표 이미지는 저장소에 유지한다. 대형 원본 카메라·실험·반복 실행
묶음은 로컬/외부 보관 대상으로 분리했으며, 전체 재감사에는 해당 원본이 별도로 필요하다.
[산출물 보관·복원 안내](docs/test-plan/artifact-storage.md)에서 제외 목록과 검증 방법을 확인한다.
저장소에 유지한 LFS 로그는 `git lfs pull`로 받는다.

## 문서 안내

| 문서 | 내용 |
| --- | --- |
| [문서 목록](docs/README.md) | 목적별 안내와 상세 계약·과거 기록 찾기 |
| [프로젝트 상태](docs/project-status.md) | 최신 구현·검증 판정, 남은 문제와 다음 작업 |
| [아키텍처](docs/architecture/README.md) | Central/Zone/Leaf 책임과 Host·Target 실행 경계 |
| [시스템 요구사항](docs/requirements/system-requirements.md) · [인터페이스](docs/interfaces/README.md) | 요구사항, 메시지·단위·시간·유효성 계약 |
| [검증 안내](docs/test-plan/README.md) · [요구사항 추적성](docs/test-plan/requirements-traceability.md) | 시험 방법, 요구사항별 시험과 실행 증거 |
| [로드맵](docs/roadmap.md) · [M12 실행 안내](deploy/README.md) | Orin NX 준비, 후속 개발 단계와 미결정 항목 |
| [개발 정책](docs/development-guide.md) | 변경·검증·학습·문서 관리 원칙 |

<details>
<summary>소스 디렉터리 안내</summary>

| 경로 | 내용 |
| --- | --- |
| `central/`, `zone/`, `vecu/` | 차량 조정·배분, Zone gateway, Leaf 판단·보호 |
| `interfaces/` | CAN/P05, 세션, 메시지·단위·유효성 계약 |
| `simulation/` | actuator·차량·전원·배터리 모델과 SIL runtime |
| `tests/`, `tools/` | 검증 runner, CARLA 확장, 예제와 분석 도구 |
| `models/`, `profiles/` | 독립 종방향 MIL 모델, Reference/보드별 설정 |
| `physical_ai/` | 인지·tracking, 학습 및 출력 동등성 도구 |
| [deploy/](deploy/) · [benchmark/](benchmark/) | Host·Target 준비와 측정 기준 |
| `docs/` | 현재 안내·계약, 검증 근거와 과거 기록 |

</details>
