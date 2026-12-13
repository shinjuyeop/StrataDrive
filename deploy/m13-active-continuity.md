# M13 제어 연속성과 저속 Learned Planner

후속 [M13.1 Classical 실측](m13-1-active-handoff.md)에서 동일한 물리 구간의 권한 인계와 정상 정차를 다시 검증했다. 아래 표와 판정은 이전 실행물의 기록이다.

기준은 GitHub `main`의 `aead5be7`이다. 실시간 시험은 Host–Orin NX–CARLA에서 `operating-v1`·`service-v2`, 독립 Central·Zone·Leaf와 Watchdog, SOME/IP·CAN/P05, 20Hz GNSS로 수행했다. 기능 SIL은 논리 10ms 물리 스텝을 사용한다. 기존 Shadow 운행의 시간과 종료 결과는 별도로 보관한다. [이전 실시간 후보](m13-active-runtime.md) · [독립 기능 SIL](m13-functional-sil.md)

## 실시간 인계와 영상 공급

`aim13c7`의 NX 원본 순서에서 이전 요청 만료 기준 새 Metric 승인은 −7.20ms, 새 계획 결정은 −4.27ms, 시험의 다음 50Hz 슬롯은 +4.44ms였다. 같은 위상으로 100Hz를 적용하면 추가 슬롯은 −5.56ms에 놓인다. 새 계획은 해당 슬롯을 1.29ms 뒤에 완성했고 제공 시각은 슬롯 이후 2.12ms였다. 기록된 Allocation 상실 판정은 만료 후 2.25ms였다.

100Hz 후보는 기존 관측 창 안에서 입력을 기다렸다가 동일 Controller 스레드에서 한 번 계산한다. 관측 중에는 할당과 독립 감시를 실행한다. 원본 계획·pose·Wheel·가용력을 검증하고 첫 Active 발행에서도 직전 정차 요청의 원천 순서를 확인한다. 이전 요청을 사용하는 동안 원본 만료와 하위 장치의 적용 구간 승인 조건을 유지한다. 수신 전에 만료된 후보를 버리고 명시적 무효화나 권한 상실은 기존 보호로 전달한다. Host와 ARM64의 `WallActivePlan.Aim13c7RecordedOrderFitsTheBounded100HzRelease`가 이 순서와 결정 경계를 재생한다.

영상 경로에서 RGB 추론은 Depth 복원과 원본 메타데이터 도착을 기다리는 동안 실행할 수 있다. Metric은 두 영상의 해시와 해당 프레임의 원본을 확인한다. 네이티브 Metric 승인 알림은 기존 5ms 강제 관측을 기다리던 Classical 경로를 깨우고 가장 최근에 실제로 관측한 force를 사용한다. Active에서 하나의 네이티브 평가가 Classical과 Learned 출력 증거를 함께 작성한다. 90ms 후보는 기존 200ms 장면 수명을 사용하며 재현 설정에서만 활성화한다.

| 100ms 영상 회차 | `aim13c7` 50Hz | `ch100c` 100Hz | `ch100d` 승인 알림·겹친 복원 | `ch100f` 첫 Active 원천 수정 |
| --- | ---: | ---: | ---: | ---: |
| 영상쌍 / queue 포화 | 600 / 0 | 600 / 0 | 600 / 0 | 600 / 0 |
| 실제 취득→RGB·Depth 콜백 p95, ms | 23.23 | 22.94 | 23.75 | 22.76 |
| 압축 / NX 수신·복원 p95, ms | 5.91 / 21.61 | 6.11 / 21.76 | 7.31 / 20.84 | 6.96 / 21.74 |
| 추론 / 네이티브 Metric 처리 p95, ms | 41.98 / 5.36 | 41.78 / 5.58 | 41.65 / 5.31 | 41.89 / 5.73 |
| 실제 취득→NX 장면 승인 p95, ms | 102.46 | 98.27 | 110.05 | 103.04 |
| 같은 프레임 NX 장면 승인→계획 결정 p95, ms | 8.71 | 8.78 | 4.73 | 6.32 |
| 실제 취득→Host 증거 ACK p95, ms | 100.26 | 100.79 | 101.60 | 101.51 |
| 승인 요청 / 물리 적용 프레임 | 4 / 6 | 5 / 5 | 0 / 0 | 6 / 4 |
| 실제 취득→첫 P05 물리 적용 범위, ms | 129.59~169.57 | 139.48~159.41 | 0건 | 149.42~169.41 |

취득→NX 승인과 장면→계획은 사용된 원본 프레임 각각 14~15쌍을 NX 단조 시계에서 대조했다. Host ACK와 콜백은 Host 단조 시계에서 계산했다. 첫 물리 적용 지연은 양쪽을 연결한 계획 두 건씩을 Host의 노출 원본과 P05 적용 영수증으로 대조한 값이다. 일부 단계의 중첩과 trial별 위상 차이를 포함한다. `ch100f`에서 기존 계획 만료는 637353443039857ns였다. 새 장면 승인이 만료 2.665ms 전에 들어왔고 새 계획 결정은 만료 0.144ms 후였다. Active 무권한 상태를 판정한 Allocation이 보호를 선택했다. 부팅 설정 문제 두 회차와 첫 Active 전 feedback 상실 회차 `ch100e`는 원본에 보관했다. 100ms 회차에서 연속 목표 대역은 0초였다.

90ms 회차 `ch90a`에서는 예정 667쌍을 모두 얻었고 queue 포화와 계획에 사용된 장면의 공급 공백은 0건이었다. 11개 요청과 11개 물리 프레임에 Classical 권한을 확인했다. 마지막 인계의 새 계획은 기존 권한 만료 12.87ms 전에 결정됐다. 기존 명령에 사용한 Wheel 원천의 다음 물리 영수증이 Controller 관측 창과 명령 만료 이후에 도착해 새 요청을 내지 못했다. 이어서 새 계획으로 교체하는 슬롯에서 기존에 검증한 원본 표본을 다시 사용할 수 있는 경계를 검증했다. 원본 시각, 식별자, 값, 감시와 하위 물리 만료 조건을 적용한다.

원본 표본 재사용을 적용한 `ch90b`에서 Classical 요청 22건을 수용하고 20개 물리 프레임에 적용했다. 최고 속도는 0.00536m/s였다. 마지막 새 권한은 다음 Allocation fault 이후에도 유효한 요청이었다. 첫 실패는 이전 핵심 피드백의 `SupportExpired`였으며, 목표 대역이나 정상 종료를 확보하지 못했다. `ch100c`, `ch100f`, `ch90a`의 첫 보호 영수증에는 0Nm가 기록됐다. 같은 영수증에서 1MPa까지 208.61~209.57ms였고 차량 위치는 유지됐다.

동일한 실행물의 반복 `ch90c`에서는 Classical 요청 70건과 P05 물리 적용 82프레임을 확인했다. 실제 최고 속도는 0.15948m/s, 연속 움직임 0.400초, 적용 구간 이동거리 0.0491m였다. 당시 계획에 사용한 Metric 장면의 공급 공백은 0건이었다. 마지막 갱신에 사용한 pose가 시간 한계에 도달해 0.5m/s 목표 대역 진입 전에 보호로 전환했다.

추가 회차는 장면이 충분한 수명을 가진 경우 30ms 시도 간격 이후 갱신을 앞당기고, 새 IMU·GNSS 콜백에서 pose 전송 작업을 깨웠다. Allocation은 정해진 시각에 수용한 새 요청과 직전 명령의 독립 피드백 만료를 따로 추적한다. 실제 출력 만료는 해당 요청과 피드백·grant의 원래 시각 중 가장 빠른 값이다. `ch90e`에서는 Classical 물리 적용 55프레임, 최고 속도 0.0850m/s, CriticalFeedback 보호를 기록했다.

30초 목표로 실행한 Classical 곡선 `cc90a`는 667개 영상쌍을 취득했다. 사용된 장면 사이 최대 공백은 1.10ms, Classical 물리 적용은 20프레임, 최고 속도는 0.00424m/s였다. 새 계획 34의 요청은 기존 물리 명령 만료 4.38ms 전 Central에 수용됐고, 두 Zone도 새 요청을 2.60ms 전에 확인했다. 다음 Allocation release는 기존 물리 명령 만료 3.00ms 뒤였다. 두 Zone은 기존 명령 만료 직후 보호를 선택하고 Central이 이를 받았다. 실제 정상 곡선 추종과 30초 목표 대역의 인수는 미달이다.

80ms 직선 후보 Classical `ch80a`와 Learned `lh80a`는 각각 예정 750쌍을 모두 취득했고 queue 포화는 0건이었다. `ch80a`는 Classical P05 85프레임, 0.460초 연속 움직임, 최고 0.17083m/s, 이동거리 0.0568m를 확인했다. 같은 원본의 취득→NX 장면 승인 p95는 115.45ms, 장면 승인→계획 5.23ms, 취득→첫 P05 적용 148.98ms였다. Central은 Front의 새 요청·명령 거부를 받은 뒤 보호를 선택했다. `lh80a`에서 적용된 2프레임은 Classical fallback이었다. 두 회차 모두 목표 대역 유지 시간은 0초, 만료 후 정상 적용은 0건이었다. 물리 프레임 간격 p95는 각각 10.021ms와 10.018ms였다. `shadow-delivery-period8.json`은 기존 감사의 허용 주기에 80ms를 추가한 뒤 같은 원본에서 얻은 값이다.

실시간 `ch90c`, `ch90e`, `ch80a`는 마지막 정상 물리 속도 0.085~0.171m/s에서 Host 독립 보호를 관측했다. Host 보호 선택부터 첫 실제 0Nm까지 0.65~1.06ms, 제동압 1MPa까지 206.43~206.72ms였다. 0.01m/s 이하를 10프레임 유지하기 시작하기까지 136.43~196.73ms였으며 첫 보호 물리 적용 뒤 0.0076~0.0221m를 이동했다. 각 지연의 기준점은 Host 단조 시계의 보호 선택 시각이다. 원본 시간은 `moving-wall-protection.json`에 보관했다.

## Learned 4301

M11의 등록된 직선·곡선, 정지 차량·보행자와 선행차 시나리오를 재사용했다. 기존 1.5~2.0m/s 취득 원본을 유지했고, 원본 경로·pose·실제 속도·force·장애물과 센서 시각을 사용해 0.3·0.5·1.0m/s 상한별 Teacher와 PlanGate를 재생했다. 속도 상한별 얻은 창은 같은 원본의 시나리오·도로·시드 분할에 포함했다. 해시 및 episode 겹침을 검사하고 평가 라벨을 열기 전에 후보와 평가기를 봉인했다. 이 데이터 보강은 실제 0.3·0.5m/s 신규 취득과 별도의 근거다.

| 분할 | 원본 episode | 기존 속도 창 | 각 추가 상한의 창 | 전체 |
| --- | ---: | ---: | ---: | ---: |
| 학습 | 48 | 8,981 | 8,981 | 35,924 |
| 검증 | 16 | 3,070 | 3,070 | 12,280 |
| 독립 평가 | 16 | 2,851 | 2,851 | 11,404 |

GRU 구조와 92,725개 parameter를 재사용했다. 12 epoch 중 검증 기준으로 checkpoint를 골랐다. ONNX FP32 크기는 두 revision 모두 486,751B다. 4301은 V3 Following decoder를 사용하고 ONNX SHA-256은 `f6808c5ecbc6a97b8d4bb001e386381df8e39ccc30ab27e7ced487f3b1241b71`이다. 4204와 새 모델은 독립 시험에서 같은 causal 입력을 사용했다.

| 독립 평가 지표 | 4204 | 4301 |
| --- | ---: | ---: |
| ADE / FDE p95, m | 0.226 / 0.589 | 0.145 / 0.346 |
| 목표 / 궤적 속도 MAE, m/s | 0.0113 / 0.0668 | 0.0090 / 0.0310 |
| 0.3m/s 정지 출발 2초 진행, m | 0.1190 | 0.4683 |
| 0.5m/s 정지 출발 2초 진행, m | 0.1801 | 0.6293 |
| 0.5m/s 정지 출발 0.1m 초과 전방 목표 | 18/51 | 51/51 |
| 0.5m/s 네이티브 PlanGate 수용 | 2,850/2,851 | 2,850/2,851 |
| 기존 상한에서 ADE / FDE p95, m | 0.211 / 0.518 | 0.218 / 0.537 |
| 기존 상한에서 네이티브 PlanGate 수용 | 2,849/2,851 | 2,847/2,851 |

0.3 및 0.5m/s에서 초기 실제 속도 0.05m/s 이하와 Teacher 전방 목표 0.1m 초과인 51개씩을 출발 집계에 사용했다. 같은 분할의 정지 유지 조건에 해당하는 창은 0개였다. 독립 모델 평가에서 원래 궤적 step/anchor 한계 위반은 두 모델 모두 0건이었다. 기존 상한에서의 두 추가 Gate 거부와 ADE/FDE 상승을 회귀 자료로 보존했다.

Orin NX의 동일 입력 512개에서 두 모델 모두 유한한 출력을 반환했다. 처음 10개 이후 추론 p95는 4204 0.832ms, 4301 0.839ms였다. Host CPU ORT 대비 최대 절대 차이는 각각 4.77×10⁻⁷과 3.58×10⁻⁷이었다. 4301의 기존 F04 원본 시간 초과 재생에서는 warm-up 이후 405개 후보가 시간 초과로 거부됐다. 지연 승인, 만료 장면, epoch·clock 변경과 모델 상실 재생에서도 승인 건수는 0이었다.

실제 Town04 Classical 60초 원본을 별도로 재생한 결과 마지막 15초의 300개에서 2초 끝점 속도는 4204의 평균 0.00344m/s에서 4301의 0.500m/s로 바뀌었다. 이 재생의 0.3m/s 감속 구간은 상위 Speed Governor가 목표를 줄이는 조건이다. Planner에 전달된 상한은 0.5m/s이므로 실제 0.3m/s 추종의 근거는 물리 시험에서 확인한다.

4301 실시간 회차 `lh90a`에서 PlanGate 수용 7건의 정지 출발 목표는 약 0.024m였다. 실시간 CARLA에 적용된 1프레임은 Classical이었다. 기존 데이터의 정지 출발 가용력은 845.07/4,225.35N으로 일정했고 두 정규화 scale은 0.01이었다. 독립 평가의 같은 51개 정지 출발 입력에서 이 두 값만 원본 실시간 관측 범위의 1,000/5,000N으로 바꾸자 2초 전방 진행이 평균 0.629m에서 0.0233m로 줄고 0.1m 초과 건수는 51개에서 0개가 됐다. 4302의 `--low-speed-force 1000 5000` 데이터 재생은 원래 데이터에 이 대체 가용력의 Teacher와 Gate 결과를 더한다.

## Learned 4302

0.3·0.5m/s 상한에 대체 가용력을 각각 한 번씩 추가했다. 범위와 재생 실행물 해시를 데이터 manifest에 기록하고 원래 가용력의 기록도 유지했다. 같은 48·16·16개 episode의 창 수는 학습 53,886, 검증 18,420, 독립 평가 17,106개다. 새로운 92,725-parameter GRU의 ONNX는 486,751B, SHA-256은 `f35b2bf763857ca76ccd8a2aa3d432250113d4fbeafa1283f996ce40378b0f2a`다. Host와 두 NX 실행 위치의 manifest 및 ONNX 해시는 일치했다.

| 확장 독립 시험 지표 | 4204 ONNX | 4301 ONNX | 4302 |
| --- | ---: | ---: | ---: |
| ADE / FDE p95, m | 0.274 / 0.697 | 0.254 / 0.572 | 0.114 / 0.262 |
| 목표 / 궤적 속도 MAE, m/s | 0.0144 / 0.1010 | 0.0158 / 0.0693 | 0.0074 / 0.0294 |
| 1,000/5,000N, 0.5m/s 정지 출발 2초 진행, m | 0.00036 | 0.0233 | 0.6697 |
| 같은 정지 출발 입력의 0.1m 초과 전방 목표 | 0/51 | 0/51 | 50/51 |
| 기존 상한에서 ADE / FDE p95, m | 0.211 / 0.518 | 0.218 / 0.537 | 0.214 / 0.542 |

0.3m/s의 같은 가용력에서 4302의 2초 진행은 평균 0.475m, 0.1m 초과는 50/51이었다. 전체 독립 시험에서 세 모델의 궤적 step/anchor 한계 위반은 0이었다. 4302의 원시 궤적 유한차분 가속도 범위는 −1.000~0.413m/s²였다. Orin NX 입력 512개의 추론 p95는 0.826ms, Host ORT 대비 최대 절대 차이는 3.58×10⁻⁷였다.

0.5m/s 정지 출발 51개에서 가용력만 바꾼 추가 입력 비교를 수행했다. 875/4,375~1,025/5,125N의 일곱 조합에서 4302는 각각 50개가 0.1m를 넘었고 평균 진행은 0.596~0.680m였다. 4301은 각 조합에서 0개였다. 1,000/4,250N과 845/5,000N에서 4302는 각각 평균 0.670m와 0.574m를 냈다. 이 비교는 ONNX 입력에 대한 민감도이며 ARM64 PlanGate와 CARLA 적용은 원본 공급 조건에서 판정한다.

ARM64에서 확장 독립 시험을 다시 재생했다. 두 모델 모두 0.5m/s 원래 가용력과 대체 가용력에서 각각 2,850/2,851개 후보를 승인했다. 정지 차량에서는 각각 1,908/1,908개, 보행자에서는 4301 6,600/6,606개와 4302 6,606/6,606개였다. 선행차의 4302 승인 수는 4,855/4,860개로 4301보다 네 건 적었고 4302의 거부 다섯 건은 10ms 추론 시간 초과였다. 이 재생은 실시간 하드웨어의 연속 운행 판정과 별개다.

## 4301 Town04 분산 기능 SIL

`functional-4301`은 기존 Town04 저속 mission에서 물리 구간과 EV 정산 6,000개를 완료했다. 실제 GNSS 1,200개가 5개 물리 프레임마다 수집됐다. 정속, 0.3m/s 감속, 정상 정차 유지 및 재출발의 기존 목표 구간을 각각 연속 3초 충족했다. 이동 거리는 20.285m, 경로 횡오차 p95는 0.0238m, 최종 0.5m/s 구간의 차체 속도 MAE는 0.00116m/s였다. 보호는 0개였고 P05 원본으로 확인한 2,862개 요청 중 Learned는 2,857개(99.83%), Classical은 5개였다. ARM64 플래너 재생 1,156행을 일치시켰으며 양단 종료 코드, CAN·SOME/IP, solver와 Host 원장 체크섬을 확인했다. 현장 Learned 추론 p95는 3.28ms, 기능 SIL RTF는 0.05256이었다.

최초 감사에서 기존 M11 비교가 mission 상한을 적용한 목표와 원래 궤적의 목표를 직접 비교했다. 현재 감사는 회차 설정과 원본 시각으로 mission 상한과 승인된 Classical 참조를 재현하고 동일 P05·solver 원본을 재감사한다. `functional-4301/planning-audit-arm64-cruise2.json`의 최종 권한 불일치는 0건이다.

직선 `functional-4301-timeout` seed 29는 0.581m/s에서 시간 초과를 주입했다. 같은 논리 결정에서 Classical을 선택했고 8.0ms 뒤 원래 P05 명령이 물리에 적용됐다. 유효한 Learned 결과를 세 번 확인한 뒤 268.0ms에 Learned 물리 적용을 재개했다. 검증 대상 512건 중 494건은 Learned, 18건은 Classical이었고 보호는 0건이었다. 영상·제어 원본, 1,300개 정산, 양단 종료와 ARM64 216행을 확인했다.

`functional-4301-scene-loss`에서 실제 주행 중 카메라 노출 6개의 공급을 중단했다. 첫 보호 전 정상 물리 적용은 470건이었다. 첫 보호 물리 영수증을 기준으로 100ms에 토크 차단, 200ms에 제동압 1MPa, 720ms에 정차했고 0.430m를 이동했다. 영상 복구 이후 정상 권한은 0건이며 마지막 178개 영수증에 정차가 기록됐다. Host 원장에는 800개 물리 정산이 있다. 800개 뒤의 계획된 연결 차단으로 CARLA 검사와 NX는 1로 종료했다. 보호 감사와 증거 보관은 각각 0으로 종료했다. 시간 값은 기능 SIL의 논리 시간이다.

## 4302 기능 및 실시간 SIL

Town04 `functional-4302-curve` seed 29의 기존 `f02` 곡선에서 1,300개 물리·EV 정산을 완료했다. 이동 거리는 15.139m, 최대 속도는 2.038m/s, 횡오차 p95는 0.0467m였다. P05 권한 집계는 Learned 507/512, Classical 5/512, 보호 0건이었다. ARM64 계획 216행, 실제 스트림과 solver를 대조했고 네 종료 코드는 0이었다. 기본 solver 변이 표본은 정차 중 잠든 프레임이었으므로 실제 substep이 있는 표본을 선택해 같은 원본을 검사했다.

`functional-4302-five-retry`는 새 Town04 세션에서 물리와 EV 정산 30,000건, 영상쌍 3,000개, 20Hz GNSS 원본 6,000개를 완료했다. 실제 0.5m/s 정속, 0.3m/s 감속, 정차 유지, 재출발 목표 창을 각각 연속 3초 충족했다. 이동 거리 140.103m, 최대 속도 0.5486m/s, 최종 정속 MAE 0.000789m/s, 경로 횡오차 p95 0.01824m였으며 보호 전환은 0건이었다. P05 권한을 확인한 14,862건 중 Learned 14,857건(99.966%), Classical 5건이었다. ARM64 재생 5,956행을 대조했다. CARLA·Host Plant·NX·보관 및 계획·스트림·solver 감사 종료 코드는 모두 0이었다.

5분 회차의 물리 RTF는 0.05168, CARLA의 실제 10ms 논리 스텝 실행 wall-clock p95는 23.91ms, NVMe 원장 영구 쓰기 p95는 15.87ms였다. 전체 실행은 wall-clock 5,837.55초였다. Host E에 약 32GiB를 보관했고 NVMe 원장 대조에서 차이는 0개였다. NX의 임시 기록은 최대 28.88MB였다. 180개 보드 샘플에서 NX RAM 2,787~4,096MB, CPU 55.3~58.2°C, 입력 전력 5.85~10.72W였다. Host GPU는 같은 수의 샘플에서 42~52°C, 11.94~21.29W였다.

정지 차량 `functional-4302-car`와 횡단 보행자 `functional-4302-pedestrian`은 각각 물리·EV 정산 2,000건을 확인했다. 제동 응답은 둘 다 논리 78.0ms였고 정차까지 각각 1.658초와 1.628초였다. 두 시험 모두 정상 정차 유지와 Stop ACK, BMS 접촉기 OFF를 확인했고 보호는 0건이었다. 최소 간격은 각각 4.343m와 4.258m, Learned 실제 권한은 각각 273/278건과 268/273건이었다. 보행자의 예정된 횡단 종료를 실제 원본에서 확인했다. 계획, 스트림 및 solver 감사와 양단 종료가 통과했다.

선행차 첫 실행은 기능 모듈이 필요한 선행차 감속 바인딩을 반환하지 못해 물리 적용 전에 종료됐다. 기존 4204 비교와 같은 기능 모듈을 해시로 대조하고 재실행한 `functional-4302-follow-retry`는 30초·3,000개 물리 및 EV 정산, Learned 적용 1,357/1,362건, 최소 간격 3.457m, 보호 0건을 기록했다. 정속 구간 간격 p95는 5.300m로 5m 기준을 초과했다. 감속 뒤 27~30초 실제 선행차는 0.650m/s, 자차는 0.360m/s, 속도 MAE는 0.290m/s로 0.25m/s 기준을 초과했다. 네 실행 종료 및 스트림·solver 감사가 통과했고 주행 품질 감사의 종료 코드는 2였다. 같은 원본 60개에서 4204와 4302의 평균 원시 목표는 각각 0.362m/s와 0.363m/s, 4302의 최종 Controller 평균은 0.348m/s였다. 폐루프의 후기 속도 부족을 기록하고 4302의 선행차 인수는 보류한다.

4302에도 동일한 Learned 시간 초과 주입을 수행했다. `functional-4302-timeout`에서 장애 직전의 차체 속도는 0.581m/s였다. 세 후보의 시간 초과를 기록했고, 첫 검출 8.0ms 뒤 Classical이 실제 물리에 적용됐다. 유효한 Learned 후보 세 개를 관측한 뒤 첫 검출 268.0ms에 Learned 물리 적용을 재개했다. 확인한 적용 512건은 Learned 494건과 Classical 18건이었으며 보호는 0건이었다. 물리·EV 정산 1,300건, ARM64 재생 216행, 네 종료 코드와 계획·스트림·solver 감사를 확인했다.

4302의 `functional-4302-scene-loss`에서 공통 카메라 노출 여섯 개를 건너뛰었다. 첫 보호 물리 영수증 뒤 논리 100ms에 토크 차단, 200ms에 제동압 1MPa, 720ms에 정차했다. 정차까지 실제 이동은 0.430m였다. 복구 뒤 정상 권한은 0건이었고 정차 유지 영수증 178개와 전체 물리·EV 정산 800건을 보관했다. 계획된 연결 차단으로 CARLA 검사와 NX가 1로 종료했고 독립 보호 감사, Plant 및 증거 보관은 0이었다.

실시간 직선 `lh902`에서 4302가 PlanGate 승인 후보를 18개 냈다. 마지막 승인 궤적의 2초 전방 진행은 0.700m, 끝점 속도는 0.5m/s였다. Central의 Learned 요청 3건과 그 권한으로 실제 적용된 P05 3프레임을 확인했다. 첫 물리 적용의 노출→물리 지연은 159.55ms였다. 마지막 적용은 시작 20.0ms 뒤였으며 차량 이동은 0m였다. 마지막 계획은 장면 444의 원래 경계에서 만료됐다. 다음 장면 453의 NX 승인은 만료 3.08ms 전이었고, 다음 50ms Learned release 예정 시각은 만료 19.25ms 뒤였다. Allocation은 만료 2.26ms 뒤 `RequestLost`로 보호를 선택했다. 취득→NX 장면 승인 p95는 99.89ms, 장면 승인→계획 결정 p95는 58.65ms였다. 667개 영상쌍을 취득했고 사용된 장면 사이의 공급 공백은 관측되지 않았다. 장면 453의 Host 증거 ACK는 취득 후 107.03ms에 도착했다.

## 운행 인수

| 시간 | 기능 SIL | wall-clock Active |
| --- | --- | --- |
| 30초 | 4301 Town04 60초와 4302 Town04 5분의 정속·감속·정차 유지·재출발 통과 | Classical 직선·곡선 목표 대역 미달. Learned 직선의 저속 짧은 주행 미달 |
| 5분 | 4302 Town04 `endurance-5` 재실행 통과. 물리·정산 30,000건 및 종료 감사 완료 | 짧은 운행 관문 미달로 미실행 |
| 15분 | 이번 후속 범위에서 미실행 | 짧은 운행 관문 미달로 미실행 |
| 30분 | 이번 후속 범위에서 미실행 | 짧은 운행 관문 미달로 미실행 |

정차·HV-off·EndAck의 새 운영 인수에는 정상 주행을 마친 독립 ECU의 종료 원본이 필요하다. 이번 회차의 wall-clock 보호 정차 및 시험 프로세스 정리는 그 운행 시간에 합산하지 않는다.

첫 5분 회차에서 완전히 읽힌 trace의 물리 영수증 4,027개를 확인했다. 보호 전환 0건이었고 정속과 감속 3초 창의 실제 속도는 각각 0.498~0.502m/s, 0.298~0.301m/s였다. 정차 유지 3초는 실제 토크 0Nm와 제동압 100kPa로 완료했다. 작업 세션 중단 당시 NX 기록 스트림은 `Broken pipe`를 남겼다. NX에 남은 원본과 Host NVMe 원장의 체크섬을 보관 사본에 대조하고, 첫 회차의 NX 임시 볼륨을 회수했다. 재실행은 새 세션과 새 결과 경로를 사용한다.

## 재현과 보존

Host 원본 및 회차별 양단 종료 코드는 `/e/stratadrive-m13-continuity.7BubuV`에 있다. 기준 `aim13c7`은 `/e/stratadrive-m13-active.c9tVQw/aim13c7`에 있다. 회차별 `evidence-chunks.jsonl`, `evidence-storage.json`, `nx/central-1.events.csv`, `nx/live-plan.jsonl`, `trial/shadow-transport.json`, `trial/trace.jsonl`을 사용한다. 기존 ARM64 운영 시험 38건 중 3건의 실패 판정은 이전 인수 기록에서 확인할 수 있다. [기존 ARM64 운영 결과](m13-active-runtime.md#검증-재현)

Host는 논리 통합 121/121, 관련 C++ 76/76, Python 61/61을 통과했다. 전체 Host CTest의 첫 실행은 1,716/1,717이었다. `Independent/M4GuardWall.DeadlineIsDetectedBeforeBlockedOwnerReturns/"drive"`를 단독으로 세 번 반복해 통과했고 전체 재실행은 1,717/1,717이었다. 처음과 재실행 로그를 모두 보관했다. NX에서는 최종 실행물로 재시도한 38개 중 35개가 통과했다. 실패는 `CoupledFiveMsPlantProgressWithoutRelaxingNativeBudgets`, `StructuredPreviewKeepsOriginalIntervalAndExpiry`, `RecoveryPreviewKeepsOriginalGateAfterStaging`로 이전과 동일했다. 원본은 `nx-native-admission-final.log`에 있다. 60초 기능 시험의 NX 임시 기록은 최대 24.57MB였고 해시 대조 이후 원격 보관은 닫혔다. 100ms `ch100f`의 보호 직전까지 보드 샘플 3개에서 RAM 3,381~3,383MB, CPU 온도 57.8~58.9°C, 입력 전력 8.2~12.5W를 확인했다. 실측 중 여유 공간은 Host E 1.8TiB, Host NVMe 22GiB, NX 71GiB였다.

```bash
bash deploy/m12_2r/profiles/prepare_operating.sh "$NEW_SOURCE"
ctest --test-dir "$BUILD" -R '^WallActivePlan\.' --output-on-failure
python3 deploy/m12_2r/audit_active_plan.py "$RUN" --plateau-ms 12000
```

실시간 비교는 기존 운영 런처 및 하드웨어 설정에서 `STRATADRIVE_M12_CONTROLLER_HZ=100`, `STRATADRIVE_M12_CONTROLLER_INPUT_WAIT=0`, `STRATADRIVE_M13_WALL_ACTIVE=classical`, `STRATADRIVE_M13_WALL_GNSS_HZ=20`으로 수행한다. 90ms와 80ms 회차의 `STRATADRIVE_M12_SHADOW_CONFIG`에는 각각 `period_frames: 9` 또는 `period_frames: 8`을 사용한다. 기존 `build/m12-2-host/local.env`, CARLA 모듈·SDK와 NX 추론을 연결한 실제 실행 파일은 원본 디렉터리의 `run-candidate`, `run-camera90`, `run-camera80`에 있다.

```bash
export PYTHONPATH=.:tests/integration/carla
python -m physical_ai.learned_planner.train prepare "$DATASET" \
  --collection "$M11_COLLECTION" --replay "$NATIVE_REPLAY" --speed-caps .3 .5 1.0
python -m physical_ai.learned_planner.train fit "$DATASET" "$MODEL" --epochs 12
python -m physical_ai.learned_planner.train export "$MODEL" --revision 4301 --following-decoder
python -m physical_ai.learned_planner.train seal "$MODEL" "$M11_COLLECTION" \
  --replay "$NATIVE_REPLAY" --evaluation-replacement "$M11_REPLACEMENT"
python -m physical_ai.learned_planner.train evaluate "$MODEL" "$DATASET" \
  --collection "$M11_COLLECTION" --replay "$NATIVE_REPLAY" \
  --evaluation-replacement "$M11_REPLACEMENT" --baseline-onnx "$BASELINE_4204_ONNX"
```

4302 재현은 `prepare`에 `--low-speed-force 1000 5000`을 추가하고 새 모델 경로와 revision 4302를 사용한다. 같은 확장 평가에서 4301을 비교하려면 해당 ONNX를 `--baseline-onnx`에 지정한다. 4204와 두 새 revision은 각각의 모델 경로에 보관한다.

기능 Learned 비교는 같은 revision에 대해 Host `HOST_LEARNED_MANIFEST`와 NX `STRATADRIVE_M13_NX_LEARNED_MANIFEST=models/4302/native.manifest`를 지정한다. 런처는 양단 manifest 해시를 대조하며 네이티브 로더는 ONNX 해시를 검사한다. 분산 CAN·SOME/IP, 20Hz GNSS, `STRATADRIVE_M13_CRUISE_REFERENCE=1`과 Host NVMe 원장 설정을 적용해 `run_distributed.sh`에 `endurance-5 11`을 전달한다. 실측 런처는 원본 디렉터리의 `run-functional4302`에 있다. [Town04 기능 재현](m13-active-runtime.md#검증-재현)
