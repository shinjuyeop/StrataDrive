# M12-2R 곡선 제어와 장시간 정상 운용

후속 clock bridge 검증에서 최종 빌드 8초 주행·정차·EndAck는 3/3, 전 프로세스 정상 종료는 2/3이었다. 실제 30초·곡선·지속 운용의 최종 인수는 열려 있다. [Clock bridge 안정화와 최종 판정](m12-clock-stabilization.md)

비교 기준은 GitHub main `6175f3e60a2ae66675eab6ee205f77be91a70fa0`와 실제 운전 소스 `ee5cc8fb3bce9225529601984bc04055702b374c`이다. 이번 시험은 Host CARLA 물리 및 actuator/EV 모델과 Orin NX의 실제 ECU 프로세스를 사용했다. 이전 직선 8초 3회 및 30초 3회의 판정은 그 빌드에만 해당한다.

## 속도 제어

직선 `m12norm3-long01`의 정상 물리 시작에서 6.95초 뒤, frame 1308의 차체 속도는 0.587773m/s, 후륜 평균은 0.587801m/s였다. 곡선 `m12norm3-curve01`은 6.93초 뒤 frame 1442에서 각각 0.587713, 0.587746m/s였다. 곡선 후륜 좌우 차이는 −0.005040m/s, 직선은 0이었다. 곡선 최고점의 P항 −0.08930m/s²와 I항 +0.095726m/s²가 합쳐져 원본 요청 +0.006426m/s²가 되었고, 구동 명령 1.9Nm와 실제 2.2Nm, 브레이크 0Pa가 기록됐다. 직선에서도 I항 +0.095269m/s², 실제 2.1Nm가 남았다.

`control_report.py`는 50Hz 요청의 의존 시각으로 실제 후륜 취득을 찾고 CAN 0.01rad/s 양자화를 적용한다. 물리에서 선택된 Drive 명령의 parent sequence와 발행 시각을 함께 대조했다. 재현한 직선 요청 2,077/2,077개와 곡선 2,012/2,012개가 원본 가속도와 1e−9m/s² 이내에서 일치했다. 초기 slew 제한은 각 12회, 진폭 포화는 0회였다. 최고점에서 적분기는 이미 감소 중이었지만 남은 양의 가속 요구가 확인됐다.

wall 전용 SpeedPI 이득을 Kp 1.4, Ki 0.08로 설정했다. Reference의 Kp 1.0, Ki 0.2, 20ms 표본 간격, 기존 slew 2m/s³, 가속도 한계 및 조건부 적분을 유지했다. 목표 입력은 0.5m/s 계단이며 Pure Pursuit와 봉인 경로는 동일하다.

| 정상 물리 측정 | 기준 직선 | 기준 곡선 | 변경 곡선 `m12c2-curve01` |
|---|---:|---:|---:|
| 최대 과속 | 17.560% | 17.549% | 4.930% |
| 차체 10~90% 상승 | 2.61s | 2.61s | 2.64s |
| 차체 ±5% 정착 | 13.89s | 13.92s | 3.58s |
| 최장 주행 대역 MAE | 0.00573m/s | 0.00599m/s | 0.01547m/s |
| 같은 대역의 최대−최소 속도 | 0.05154m/s | 0.05178m/s | 0.07436m/s |
| 최대 차체 가속도 | 0.2380m/s² | 0.2380m/s² | 0.3209m/s² |
| 최소 차체 가속도 | −0.4917m/s² | −0.0124m/s²¹ | −0.4892m/s² |
| 횡방향 / 방향 오차 p95 | 해당 없음 | 0.00520m / 0.1274° | 0.00295m / 0.0907° |

¹ 기준 곡선은 정상 제동 전에 보호로 전환됐다. 정착은 마지막 정상 속도 요청까지 ±5%를 유지한 시점이며 마지막 구간이 1초 이상일 때만 산출했다. MAE와 변동 폭은 같은 요청 구간에서 목표 ±0.05m/s의 가장 긴 연속 차체 기록을 사용했다. 밴드 진입이 앞당겨져 초기 과도 응답을 더 많이 포함한다. 실제 10ms 격자에서 계산한 차체 가속도이며, 최고 속도는 정상 적용 전체에서 차체와 후륜 둘 중 큰 값이다. 정속 대역과 회차 전체의 합격 여부는 기존 `audit_stability.py`, `audit_route.py`로 별도 판정했다.

## Host 수신과 물리 적용

이전 곡선 frame 4771의 실제 적용은 Host monotonic 957952590072871ns, 다음 release는 957952599933861ns였다. 68693/68694/68695의 원본 도착 여유는 각각 +2.767326/+2.165555/−0.369441ms였다. 68694는 release 뒤 약 0.980ms 동안 인과·freshness·2ms reserve를 함께 만족했다. 4772에서는 957952605634059ns에 로컬 보호 제동이 적용됐다. 해당 시점의 공유 게시, 변경 없는 UE ingress, 실제 admission과 stage가 원본에 없어 어느 스레드가 이 기회를 놓치게 했는지는 특정할 수 없다.

새 Host Plant는 받은 NX sequence·observed와 최초 공유 게시 전후를 원래 Host monotonic으로 기록한다. 같은 수신 묶음에서 다음 메시지에 의해 대체된 출력은 게시되지 않는다. UE는 변경된 실제 ingress, 예정 release, release 후 첫 pump의 관측 identity, 실제 선택 pump, stage admission, stage 완료, PrePhysics와 post-physics 취득 경계를 보존한다. `wall_first_due_pump_ns`의 0은 해당 프레임에서 release 이후 시작한 pump를 관측하지 못한 경우다. 물리 수신 증거와 선택하지 않은 proof는 구분된다.

후보 1은 내부 성공 응답 직렬화를 없앴고 idle 대기가 실제 release를 넘은 경우 공유 slot을 다시 읽는다. 후보 2는 검증된 원본 구조를 stage에 직접 전달하고 실제 선택한 snapshot의 JSON 변환을 PrePhysics 이후로 옮겼다. 크기 제한, 원본 packet 검사, session/owner, eligible/accept 및 최종 PrePhysics 검사는 동일하다. 정상 곡선에서 선택 pump→stage admission p50/p95는 후보 1의 61.3/69.1µs에서 후보 2의 34.0/43.5µs로 측정됐다. 두 회차의 Host Plant 수신→공유 게시 p95는 8.0/10.6µs였다. 이는 독립 실행의 분포 비교다.

후보 1 곡선의 첫 Host latch는 `wall_solver_stream_rejected`였다. 마지막 정상 물리는 frame 2500이었고 2,004개 원본 solver/receipt가 보존됐다. 당시 코드는 frame, ticket, solver 형식, writer 실패를 같은 이유로 보고했다. 정확한 분기는 미확정이다. 후보 2에서 원인 코드를 분리하고 PrePhysics에서 거절된 실제 ticket을 진단에 남긴다. 후보 2 직선 단기에서는 frame 960의 실제 PrePhysics→취득 끝이 3.863ms였고 다음 release 뒤 최초 일치한 세 actuator proof 5840은 1.710ms 뒤 도착해 여유가 −0.264ms였다. 961의 정상 적용은 성립하지 않았다. 후보 3에서는 PrePhysics에서 바로 두 PhysX 후륜 속도를 읽고 post-physics 측정 뒤 원본 proof를 포맷한다. 320개 각 bin의 구동 토크는 같은 물리 경계에서 읽은 네 휠 설정과 전부 대조한다. 실제 preemption 주체는 확인되지 않았다.

## 장시간 시계

기존 고정 offset 계약의 startup 8개 원본 왕복 구간을 교차한 뒤 양쪽 1ms 여백을 유지했다. 매 성공 재확인은 최신 왕복 구간 전체가 고정 bound에 들어가야 하며 원래 freshness는 1초다. 후보 2 곡선은 실제 133회 재확인 중 72회 성공, 마지막 성공은 시작 후 36.188초였다. 마지막 49회가 연속 거절됐다. 이전 성공으로부터 약 1초 뒤 Host가 보호를 선택했고 NX Plant에도 `CARLA clock or sensor order` 거절이 기록됐다. 그전에 30.180초 연속 차체 속도 대역, 30.200초 곡선 노출 및 NX NormalStop Complete가 있었으나 정상 EndAck가 없었다.

독립 SSH 4-stamp 관측은 320.943초에 1,280회였다. RTT p50/p95/p99/max는 0.903/1.871/2.032/322.388ms였다. 처음과 마지막 8회 교집합 폭은 각각 0.487/0.336ms, 중심 이동은 −3.446ms였다. 양 끝 구간의 최단 거리도 3.035ms여서 왕복 분산만으로 같은 고정 offset을 설명할 수 없었다. 이 자료에 기존 갱신 규칙을 대입하면 1,272개 중 322개가 들어갔고 마지막은 91.757초였다. 이는 독립 관측의 재생 결과이며 실제 ECU 갱신 횟수는 각 주행의 `native-clock.csv`로 계산한다.

고정 주파수 보정도 별도로 시험했다. 초기 자료에서 네 타임스탬프의 인과 부등식을 모두 만족하는 기울기 구간을 구하고 중간값을 고정한 뒤 미래 표본과 비교했다. 독립 관측 첫 60초로 계산한 −9.493ppm은 남은 1,040개 중 1,017개를 포함했다. 실제 후보 2 곡선의 초기 20초로 계산한 −10.238ppm은 이후 94개 중 25개만 포함했고 53개는 예측 bound와 겹치지 않았다. 한 구간의 연속 거절이 4.617초였다. 실제 운전에서는 기존 검사를 유지했다. 시간에 따라 달라지는 사상은 이미 보낸 물리 취득, 보류된 휠, HV 의존 및 원본 P05에 대해 동일 시각을 계속 돌려주는지 독립 검증해야 한다.

## 최종 동일 빌드의 판정

고정 소스는 `42f3447eddaa00fd45dd9e9ed2d6ab0c56dd16da`이다. 모든 정식 회차에서 Host·NX 해시, UE 설치와 원본 복원, launcher와 환경을 대조했다. 단기 시험은 800 tick과 500ms 대역, 장기·곡선 시험은 4,900 tick과 30,000ms 대역 요청을 사용했다. 물리 10ms, actuator 1ms, solver 320 bin, Controller 50Hz, 2ms owner/4ms 감시, HV 30ms와 staging reserve 2ms를 유지했다.

| 회차 | 판정 | 정상 / 정차 유지 / 보호 frame | 최장 연속 차체 대역 | 대역 MAE | 정상 선택 여유 최소 / 중앙 | EndAck | UE / Plant / NX 종료 |
|---|---|---:|---:|---:|---:|---|---|
| short01 | PASS | 472 / 247 / 0 | 0.610s | 0.03621m/s | +0.920 / +2.056ms | 있음 | 0 / 0 / 0 |
| short02 | PASS | 472 / 247 / 0 | 0.610s | 0.03625m/s | +0.236 / +2.041ms | 있음 | 0 / 0 / 0 |
| short03 | PASS | 472 / 247 / 0 | 0.610s | 0.03617m/s | +1.163 / +2.079ms | 있음 | 0 / 0 / 0 |
| curve01 | FAIL | 1,921 / 0 / 2,895 | 16.160s | 0.01996m/s | +1.214 / +1.279ms | 없음 | 0 / 1 / 1 |
| long01 | FAIL | 2,280 / 0 / 2,538 | 19.750s | 0.01876m/s | +1.150 / +1.248ms | 없음 | 0 / 1 / 1 |

나머지 frame은 INIT 등 정상 구동 명령 이전의 물리 구간이다. 단기 세 회차는 독립 세션이며 같은 8초 실행물로 800개씩 solver·EV·WAL 정산, HV-off 및 Complete를 확인했다. 직전 빌드 단기/장기 직선 성과와 합산하지 않았다. 실패한 장기·곡선의 각 4,900개 Host 정산에는 후속 로컬 제동 물리가 포함된다. 두 회차의 마지막 NX 버스 관측은 각각 약 400V였다. 단기의 마지막 버스 관측은 0.0023~0.0025V였다. 명령 여유는 정상 선택된 물리에 대해 원래 시계 상한·전체 물리 구간·reserve를 적용한 보수적 하한이며 보호 뒤의 도착 후보는 포함하지 않는다.

최종 곡선은 차체/후륜 0.524643/0.524658m/s, 과속 4.932%, 횡/방향 오차 p95 0.00256m/0.0899°, 곡선 대역 16.20초였다. 원래 경로 identity와 원본 pose의 NX 제어 계보는 일치했지만 NX 종료 이후 Host 보호 물리가 남아 전체 frame 대응은 실패했다. 최종 장기 직선의 최대 과속은 4.919%였다. `clock01.json`의 실제 곡선 재확인은 38/101회, 마지막 성공은 19.174초였다. `clock-long01.json`의 장기 직선은 45/114회, 마지막 성공은 22.742초였다. 두 경우 모두 마지막 약 1초 동안 성공이 끊겼고 NX Plant의 clock/sensor 검사가 거절됐다. 최종 곡선 Brake slot 10174에는 종료 시 start/end가 0인 행도 있다. 그 release는 Host 보호 선택에 대응하는 NX 시각 상한보다 77ms 뒤다. 최초 보호 전에 4ms watchdog latch가 작동했다는 근거는 없다. 전체 회차의 watchdog coverage는 FAIL이다.

최종 곡선의 정상 구간에서 Host Plant 수신→게시, 게시→선택 pump, release→첫 due pump, 선택 pump→admission, admission→stage, stage→PrePhysics, PrePhysics→실제 차체·바퀴 취득 끝의 p95는 각각 0.0078, 0.5681, 0.0022, 0.0469, 0.0362, 0.0033, 0.8797ms였다. 물리 취득 뒤에는 frame/원본/solver를 담은 receipt가 공유되고 Host Plant가 EV를 정산한다. 과거 4772에는 이 분해를 소급 적용할 수 없다.

| 요청 판정 | 상태 | 근거 |
|---|---|---|
| 1. 종방향 과속 원인 및 개선 | PASS | 두 경로에서 원본 PI·가속도·토크 확인, 최종 측정 두 경로 모두 10% 이내 |
| 2. Host 물리 적용 지연 | OPEN | 단계별 지연과 처리 비용 감소를 확인했다. 과거 단일 실패의 UE 미선택 원인은 미확정 |
| 3. 0.5m/s 곡선 반복 | FAIL | 최종 빌드 첫 회차 보호로 중단, 3/3 미달 |
| 4. 1.0m/s 직선 및 곡선 | BLOCKED | 곡선 3회 통과 선행 조건 미달 |
| 5. 2.0m/s 직선 및 곡선 | BLOCKED | 같은 선행 조건 미달 |
| 6. 장시간 clock bridge | FAIL | 320.943초 원본 관측과 실제 주행 재확인 만료, 고정 주파수 후보의 후속 표본 검증 실패 |
| 7. 5분 정속 주행 | BLOCKED | C3~C5 미충족. 300초 연속 정속 및 이후 정상 정차는 미실행 |
| 8. 정상 정차 및 종료 | FAIL | 최종 단기 3회 PASS. 최종 장기와 곡선은 보호 전환과 EndAck 누락 |
| 9. 최종 직선 반복 회귀 | FAIL | 8초 3/3 PASS, 30초 첫 회차 FAIL로 후속 두 회차 중단 |
| 10. 기존 기능 회귀 | PASS | native 1,711/1,711, wire 4/4, WAL 6/6, M4 15/16으로 기존 단일 실패와 일치 |
| 11. R3 종료 | FAIL | C3·C5와 최종 장기 직선 기준 미달 |
| 12. M12-2R 잔여 | OPEN | 원래 센서·명령·EV 계보까지 대조한 시계 모델 검증, 곡선/장기 직선 재시험, 이후 1·2m/s 및 5분 운용 |

### 실제 시간, 저장 공간, 회귀

최종 단기 3회 simulation/wall active ratio는 1.000410~1.000466, tick p50은 10.000ms, p95 10.505~10.810ms, p99 10.706~11.036ms, 최대 11.239ms였다. 정상 Actual age 상한 p95는 6.433~6.815ms였다. 단기 3회 누락·4ms 위반·물리 skip·만료 적용·보호·queue overflow는 모두 0이다. 최종 곡선/장기 직선은 보호 구간 포함 active ratio 1.000073/1.000082, tick 최대 11.042/10.639ms, skip과 만료 적용은 0이었다. 실패 회차 전체를 정상 실시간 성능으로 판정하지 않았다. 장기 직선의 Central/Front/Rear 수신 high-water는 3/2/2, authority는 3/2/3, SDK evidence는 70/25/31, overflow는 모두 0이었다. 해당 관측의 NX CPU 최고 온도는 57.312°C였다. `*-summary.json`, `resources.csv`, `nx/tegrastats.log`에 CPU·메모리·쓰기량 원본과 집계가 있다. 5분 메모리 추세 자료는 없다.

49초 정상 원본 약 2.002GB를 기준으로 322초 전체 물리 구간에 약 13.2GB를 예상했다. 그중 활성 engine spool 약 2.06GB, NVMe의 wire·WAL 약 2.53GB, NX에서 가져올 원본 약 3.54GB다. 캠페인 시작 시 Host 증거 볼륨 약 61.9GB, NVMe 4.31GB, 기존 주행 spool 볼륨 약 3.1GiB, NX 약 52GiB 여유를 확인했다. 후보 3은 활성 spool을 `/d/shin/StrataDrive/build/m12-curve-active`, wire·WAL을 Host NVMe에 두었다. 종료 후 해당 회차의 파일을 `retained/{wal,spool}`에 복사해 파일별 SHA-256 일치를 확인하고 원래 절대경로가 이를 가리키도록 했다. 과거 주행 원본은 보존했다.

streaming 설정에서 watchdog은 요청 horizon에 여유 시간을 더해 2ms slot을 디스크로 내보낸다. UE의 950개 제한은 메모리 전용 경로에 적용되며 streaming solver/receipt/ingress는 256-entry writer, Plant wire는 512-entry writer, SQLite WAL은 64-entry queue를 사용한다. launcher의 32,200 tick과 300,000ms plateau 설정은 표현 범위에 들어간다. 코드는 50Hz의 실제 속도 대역 연속 관측 이후에만 정차를 요청하고 최종 frame·durable·settled 수와 EndAck를 대조한다. 32,200 tick에서의 writer 여유와 최종 정산은 실측해야 한다.

원래 R2 및 S1 근거, R4 보호, M11·Reference SIL과 M12-2B 근거를 보존했다. 새 고장 주입을 수행하지 않아 R4는 기존 빌드 검증 범위다. 모델 검사는 `ASSET_HASHES_MATCH`와 GRU planner revision 4204를 반환했다. 기존 GRU 4202/4204와 D-FINE 자산, Git LFS 목록 및 정책에 변경이 없다. 기존 M4 실패는 `M4AsyncRuntime.TransportTraceCorrelatesOriginalAuthorityWithoutChangingPhysicalResponse`다. 사용자 수정 두 파일 SHA-256은 각각 `05c4077c4a5e40d6ea5fa2dce1cb8c778f0c0cab1f6ba60f7786bab82dad9caf`와 `24ed2eed3893996a952f8a968ebb9abbf744cd12be617762acad1b9f662e00ad`다.

### 고정 실행물과 원본

| 항목 | SHA-256 |
|---|---|
| Host Plant | `bf3df3f53d35fb42fb8afbc7511e45708058e2cdb659f0f1c1d63fb26d885b08` |
| NX adapter | `c4a118b6b8afe38fce7cd48536071be16c0a8cecfb9097cf21c31b036b7b9a9d` |
| UE Carla module | `67095c2cedf30726412c2f563da01094634f48b21b8020f48cbd75e20004bdfe` |
| PhysXVehicles | `f036d6c03ac51347d076e64dc827787f693685da5451cd552cde536227a6b3ce` |
| 회차 launcher `run` | `1fd1352502a591cb76867c750bdb7dd8d20866017040400a5640e9900b02c4c9` |
| 고정 `runtime.env` | `9958a0397b85e005751e0ecc8f9f6a7e920e13710a6289a767274383eac0321c` |
| Host 해시 목록 | `004025f51516dc665f080c5127055cd4d2718cf313c9f11d803ffd2997d0dd18` |
| 시험 후 복원한 원본 UE module | `099f15274e768049c774166b17eb55838e672f9098f7d9e9f89aeddab6f81134` |

Host 원본은 `/e/stratadrive-m12-6175f3e6/candidate{1,2,3}/raw`, NX 원본은 `/home/jetson/stratadrive/m12-2r-164048f5/results`의 동일 이름 회차에 있다. 최종 회차 접두사는 `m12c3-`다. 별도 320초 관측은 `/e/stratadrive-m12-6175f3e6/clock-survey.csv`에 있다. 기존 직선 6회와 이전 곡선은 `build/m12-normal-close/raw`에 있다. 최종 바이너리, module build 명령, 검증에 사용한 launcher, 설정 및 해시 목록은 `candidate3`에 보존했다.

### 재현

보고 커밋에서 원본 재감사는 아래와 같이 실행한다. 실패 원본에 대한 기존 route 및 stability 감사는 종료 코드 1을 반환한다.

```bash
base_dir=/e/stratadrive-m12-6175f3e6
frozen="$base_dir/candidate3"
trial="$frozen/raw/m12c3-curve01"
python3 deploy/m12_2r/audit_repeats.py "$frozen/raw/m12c3-short"{01,02,03} --ticks 800 --plateau-ms 500
python3 deploy/m12_2r/control_report.py "$trial" --profile wall
python3 deploy/m12_2r/host_stage_report.py "$trial"
python3 deploy/m12_2r/clock_acceptance.py "$base_dir/clock-survey.csv"
python3 deploy/m12_2r/clock_acceptance.py "$trial/trial/native-clock.csv"
python3 deploy/m12_2r/audit_route.py "$trial" tests/integration/carla/scenarios/m8_curve30_v1.json 0.5
```

실제 Host에 `repro-source`와 `repro-series`를 준비했다. 별도 checkout에서 실제로 실행한 `m12c3repro-short01`도 800 frame, 정상 정차와 EndAck, 전 프로세스 종료 0으로 PASS였다. 이 추가 재현은 정식 3회와 따로 보관했다. 새 회차는 기존 자료와 겹치지 않는 번호를 사용한다. 이 checkout은 고정 물리 소스이고 설정 중 series 이름만 재현용으로 구분한다. launcher가 매회 Host와 NX 해시를 대조한 뒤 기존 module을 설치·복원한다.

```bash
cd /e/stratadrive-m12-6175f3e6/repro-source
series_dir=/e/stratadrive-m12-6175f3e6/repro-series
(cd "$series_dir" && sha256sum --quiet -c host.sha256)
bash "$series_dir/run" short 02
```

동일 방법으로 단기 직선에는 `short`, 30초 대역 직선에는 `long`, Town04_Opt sector 160 곡선에는 `curve`를 사용한다. 정확한 설치/실행·복원 명령과 회차별 변수는 [고정 launcher 사본](m12_2r/run_curve_profile.sh)에 있다. 현재 C3 및 C5 판정 때문에 속도 확대와 5분 정속을 합격 시험으로 실행하지 않았다.
