# M11-5 Learned Planner 및 Safety Supervisor

**M11-5 부분 완료 / M11 OPEN.** F04 선행차 추종에서 정상 폐루프와 F05 사용률 기준이
미달했다. 기준은 GRU 4202이며 가중치와 기존 수용 조건을 유지했다.

[F04 후속 원인·개선·판정](../m11_following_v1/README.md)

[수집·고장 프로파일](../../../../profiles/m11-supervisor-v1.json) · [M11 판정 기준](../../m11-functional-protocol.md) · [M11-4 모델과 원본](../m11_learned_v1/README.md)

CARLA 원본은 `/e/StrataDrive-m11-5`, 봉인된 GRU 4202는
`/e/StrataDrive-m11-4/models/formal/native.manifest`에 있다. 기준 비교는 M11-3의 Town04_Opt
경로·actor·seed 11과 29, RGB·Depth 2K·10Hz, 10ms 물리와 동일한 가용력·배분 설정을 사용한다.
원본의 실행별 `server-trial.json`은 native 실행 파일 및 fixture의 SHA-256을 기록한다.

## 기준 모델의 원본 재생

M11-4의 Validation 재생은 94.79%, 실제 직선 shadow는 100%, 선행차 shadow는 72.84% 수용했다.
선행차에서 clearance 95개와 coverage 15개가 거절됐다. 독립 보행자 FDE p95는 1.104m였다.
Validation의 곡선 FDE p95는 1.904m였다. MLP의 독립 궤적·속도 오차가 GRU보다 작았으며,
폐루프의 최초 모델은 봉인된 GRU 4202다.

- F04 첫 clearance 거절은 21점 중 인덱스 18에서 발생했다. 차체 앞 이동량 2.088m에
  1m를 더하면 관측 상한 3.062m를 넘는다. Learned와 Classical의 0.2초 목표 속도는
  각각 1.586m/s와 1.453m/s였고 단순 궤적 적분의 종점 거리는 2.152m와 2.018m였다.
  선행차 가시면은 앞 8.015m, 상대 종속도는 −0.635m/s이며, 가용 제동력은 4,225N,
  정지 거리는 1.850m였다.
- F04 첫 coverage 거절은 인덱스 17의 차량 전방 꼭짓점이 원래 장면 좌표 기준
  6.991m에 도달한 경우다. 마지막 지원 지점은 6.989m였다.
- 곡선의 최대 오차 사례는 초기 속도가 일치했고, 이후 Teacher의 강한 감속을 충분히 반영하지
  못했다. 보행자 대표 사례의 Learned 목표는 1.301m/s, Teacher는
  1.038m/s였다. 이 대표 사례에서 두 궤적은 게이트를 통과했다.

두 후보의 21점, 점간 가속도, 측정 외곽·상대 속도·불확실성, 가용력과 거절 지점을 같이
보관한다. [4202 원본 대조](baseline-diagnosis.json)

## 선택과 소비 계약

계획 생성은 20Hz이고, 동일 release의 두 후보를 `release + 10ms`에서 교체한다. 두 스트림의
`PlanGate`가 원본 scene과 source identity를 독립 보유한다. 누락된 release 이후에도 sequence와
stamp 비교 상태를 유지한다. Learned가 거절되면 같은 slot의 승인 Classical을 선택한다.
재진입에는 연속 3개 검증이 필요하며 보호 상태는 세션 내에서 latch된다.

기존 50Hz Controller의 실제 목표 속도와 world goal을 선택된 계획에서 계산한다.
원래 계획 만료가 request와 dependency의 상한이다. 10ms 배분에서는 실제 사용 중인 계획의
수명, 명령이 유효한 시간 범위의 차체 경로와 최신 정지 여유를 검사한다. 최초 승인에는 21점
전체의 기존 `PlanGate`를 적용한다. 두 기한은 유지하며 scene 수명은 노출부터 200ms다.

초기 보행자 실행에서 8.761s에 갱신된 정차 root가 있었으나, 하위 grant의 만료는 이전 root의
8.771s였다. 다음 10ms 물리 구간은 8.779s까지여서 수용기가 거절했다. 새 계획 admission에도
유효한 정차 root를 갱신하도록 연결했다. 갱신의 만료 상한은 새 계획의 원래 기한이다.

## 재현

ORT 활성 build에서 `m7_wheel_shadow`, `m7_functional_test`, `m11_classical_replay`를
빌드한다. M11-3과 같은 실행 인자에 `--learned-control MANIFEST`를 추가한다.
F06·F07은 직선에서 `--learned-fault timeout|invalid|both|shared`를 사용한다.
Learned 실제 사용이 선행한 40번째 예정 release부터 42번째까지 등록 고장을 적용한다.
보호가 시작되면 후속 주행 승인 없이 기존 차단 경로를 유지한다.

`audit_m11_classical.py`는 승인 궤적에서 속도·goal을 다시 계산하고, Controller의 가속도·곡률
요청을 CAN/P05 command parent 및 Actual과 대조한다. 세 역할의 Actual이 같은 Controller
request에 연결되고 원래 expiry가 전체 10ms 물리 구간을 덮을 때만 해당 release를 센다.
`audit_m7_1r_work.py`는 하위 CAN/P05와 solver·EV 정산을 따로 감사한다.
`plot_m11_classical.py --reference-audit PATH`는 동일 시나리오의 Classical 기록을 겹쳐 그린다.

원본 경로 구성은 실행별 `server-trial.json`, `trial/trace.jsonl.gz`, `trial/metric-pairs.jsonl`,
`trial/{rgb,depth}/`, `audit/results.json`, `solver-audit.json`이다. 실행별 상대 경로와 원본
receipt 해시는 [기계 판독 결과](results.json)에 있다.

## GRU 4202 기능 결과

같은 Town04_Opt 조건에서 seed 11과 29를 실행했다. 사용률 분모에는 warmup 후 예정된
50Hz 주행 release를 포함하며 fallback·거절·보호 구간도 유지한다. F03에서는 기존
NormalStop이 주행 제어를 인계받은 시점 이후를 분리했다. 각 seed에서 물리 제동 94 release와
StopLease 이후 490 release(정지 차량) 또는 500 release(보행자)를 기록했다.

| 조건 | Learned 실제 사용, seed 11 / 29 | 물리 결과, seed 11 / 29 |
| --- | --- | --- |
| F01 직선 | 507/512 · 507/512, 각각 99.02% | 속도 MAE 0.0064 · 0.0064m/s, 진행 15.15 · 15.15m. 통과 |
| F02 곡선 | 507/512 · 507/512, 각각 99.02% | 횡오차 p95 0.028 · 0.042m, heading p95 0.350° · 0.616°. 통과 |
| F03 정지 차량 | 273/278 · 273/278, 각각 98.20% | 첫 정상 제동 78ms, 정차 1.628s, 외곽 여유 4.377 · 4.370m. 통과 |
| F03 보행자 | 263/268 · 263/268, 각각 98.13% | 첫 정상 제동 78ms, 정차 1.628s, 외곽 여유 4.410 · 4.406m. 통과 |
| F04 선행차 | 359/1012 · 358/1012, 35.47% · 35.38% | 속도 MAE 1.000 · 1.000m/s, 추종 간격 p95 14.282 · 14.307m, 두 seed 보호 전환. 미달 |

F03 네 건은 original Normal Brake Actual과 60ms 정차 확인, StopLease/ACK, BMS HV-off,
Complete 및 마지막 1초 정차를 모두 관측했다. F05는 직선·곡선·정지 차량·보행자에서
통과했고 선행차 두 건에서 미달했다.

F06은 timeout과 NaN 출력을 각각 두 seed에서 주입했다. 네 건 모두 감지와 같은 시각에
Classical request를 발행하고 약 8ms에 원본 Actual 적용을 확인했다. 이후 연속 3건의
Learned 승인 뒤 복귀했으며 그 전 무효 AI 사용 및 보호는 0건이었다. 전환 주변 실제
조향 slew는 최대 약 1rad/s, 실제 종가속도는 0.317~0.340m/s²였다.

F07은 두 후보 무효와 공유 pose 누락을 각각 두 seed에서 시험했다. 첫 무효 admission에
기존 보호를 선택했다. 모두 약 208ms에 실제 제동 압력 1MPa 및 구동 토크 0N·m, 0.448s에
물리 정차를 기록했다. 주입 시간 이후에도 새 camera pair 86개와 유효 pose 869개를 받았고,
이후 정상 주행 요청은 0건이었다. 같은 세션에서 보호를 유지했다.

## F04 미달과 revision 4203

4202는 두 seed에서 약 10.03초에 보호를 선택했다. seed 29의 실제 속도는 2.070m/s,
직전 Learned 목표는 1.946m/s였다. 새 관측으로 산정한 통로는 3.899551m였다. 보수적 정지거리
2.900069m와 최소 1m 여유를 합하면 3.900069m가 필요했다. seed 11도 같은 clearance 검사를
통과하지 못했다. 같은 seed의 M11-3 Classical 차량은 추종 구간을 유지했다.

4203은 동일 ONNX 가중치에 관측 객체용 감속 디코더를 적용한 시험 revision이다. 모든 점에서
위치·가용 마찰 제동력·관측 거리로 도달 가능한 감속 곡선을 계산하고, 학습 속도를 유지할 수 있는
최대 비율로 원래 21점을 재구성한다. 관측 지원은 전체 궤적에서 요구한다. 속도는 학습 출력과
감속 곡선으로 결정하며 진행량을 따라 등록된 경로를 보간한다. Raw·변경 궤적과
속도 잔존 비율을 함께 남겼다.
[4203 디코더 프로파일](../../../../profiles/m11-supervisor-envelope-v1.json)

기존 Train의 선행차 두 기록에서 warmup 후 수용은 4202의 274/298에서 4203의 287/298로
늘었다. Validation의 선행차 두 기록은 552/684에서 679/684로 늘었다. 해당 Validation
기록에서 변경된 궤적 169개와 267개의 학습 속도 잔존 비율 중앙값은 0.728과 0.772였다.
보행자 Validation 한 건에서는 124/133에서 110/133으로 줄었고, 이 기록의 미수용 사유는
두 revision 모두 timeout이었다.

F04 seed 29에서 4203은 목표를 낮춘 뒤 11.14초에 보호에 진입했다. 실제 속도 1.821m/s에서
객체 여유 3.322834m는 2.326472m의 보수적 정지거리와 1m 여유를 함께 수용하기 부족했다.
이때 같은 release의 마지막 실제 주행 요청은 Classical의 1.622m/s였다. 사용률은 39.82%,
속도 MAE는 1.000m/s였다. 변경된 Controller 기록 225개에서 학습 속도 잔존 비율 중앙값은
0.863이었다. 4203은 기능 기준으로 채택하지 않았다.

4203의 첫 CARLA 실행은 준비 중 서버 종료로 끝났다. 정상 종료한 재시도와 첫 시도의
receipt를 각각 `f04-29-4203-retry`와 `f04-29-4203`에 보관했다.

독립 재생은 기존 Train·Validation·평가의 Town04·05·06 밖에 있는 Town01_Opt 도로 4,
seed 44001·44002를 수집 전에 등록했다. Classical으로 주행한 두 원본의 같은 release에
4202와 4203을 재생했다. 4202는 337/346·396/405, 4203은 342/346·401/405를 승인했다.
clearance 거절은 두 기록 모두 9건에서 4건으로 줄었다. 변경된 195·253개 계획의
0.2초 목표 속도 감소 중앙값은 0.0163·0.0156m/s, 종점 진행량 감소 중앙값은
0.102·0.078m였다. 이 재생은 F04의 실제 추종 미달 판정을 유지한다. 등록 및 원본은
`/e/StrataDrive-m11-5/fresh-f04`에 있다.
[독립 재생 등록](../../../../profiles/m11-supervisor-envelope-evaluation-v1.json)

## 독립 감사 및 회귀

GRU 4202 본 실행 18건의 CAN/P05·Actual·solver와 단일 EV 정산 28,200개 물리 구간이
독립 감사에 통과했다. 정상 명령의 전체 구간 만료 여유 최솟값은 1ns, 에너지 정산 잔차의
최댓값은 2.15×10⁻⁸J 이하였다. F04 두 건은 물리 원본 감사를 통과했으며 기능 수치는 미달했다.
4203의 F04 재시도도 별도로 2,300개 물리 구간을 감사했다.

기록을 변조한 재생에서 만료 연장, 목표점 변경, Controller 곡률 변경을 각각 검출했다.
별도 native boundary 재생은 timeout, 늦은 admission, 만료 scene, 잘못된 epoch·clock,
모델 파일 누락에서 Learned 승인 0건을 기록했다.

기본 Host CTest는 1,725/1,726, 영향 범위는 88/88, ORT 활성 기능·Wheel은 91/91,
Python 데이터 검사는 4/4였다. 유일한 CTest 실패는 기준 커밋에서도 재현한
`M4AsyncRuntime.TransportTraceCorrelatesOriginalAuthorityWithoutChangingPhysicalResponse`다.
회귀 로그는 `/e/StrataDrive-m11-5/regression`에 있다.

본 실행의 Host 추론 지연 p95는 episode별 1.16~4.31ms였다. 런처 기준 소요 시간은
182.9~474.4초였으며, 제어 수용은 10ms 물리 clock에서 판정했다. 이 wall-clock 로그는
M12 이식 비교용이다.

## 시각화

- [F03 보행자 정상 정차와 Classical 동일 seed 비교](f03-pedestrian.png)
- [F04 선행차 추종에서 원래 clearance 보호가 작동한 사례](f04.png)
- [F06 무효 출력 주입과 Classical 전환·Learned 복귀](f06-invalid.png)

## M12 착수 자산

4202 파일은 `/e/StrataDrive-m11-4/models/formal/`에 봉인했다. `native.manifest`, `planner.onnx`,
`normalization.json`, `parity.json`, 데이터/평가 manifest와 원본을 보유한다. M11-5의 원본과
F04 실패 receipt는 동일 2K·10Hz Reference의 비교에 사용한다. M12는 Orin NX 단독 배포를
먼저 진행하며, Native 추론과 시스템 wall-clock 지연 및 M10 정상 정차 전체를 실측한다.
Thor 독립 비교는 장비 사용 가능 이후 수행한다. Host 측정값만 확보했다.
