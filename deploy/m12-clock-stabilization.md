# M12-2R Host–Orin NX clock bridge qualification

기준 main은 `80b00dec72e426919b58276ed5e8984ec1bfab2c`, 이전 차량 실행 소스는 `42f3447eddaa00fd45dd9e9ed2d6ab0c56dd16da`이다. 원본 측정은 두 장치의 CLOCK_MONOTONIC을 사용했다. CARLA의 물리 시간을 시계 보정에 사용하지 않았다. 설계와 변환 지점은 [시간 변환 계약](m12-clock-contract.md)에 있다.

## 실패의 재현과 시계 진행률

이전 독립 관측 320.942705초, 1,280회에서 RTT p50/p95/p99/max는 0.903063/1.871210/2.031705/322.387594ms였다. 첫 8개와 끝 8개의 교집합 폭은 0.486979/0.336323ms, 중심 변화는 −3.446300ms, 최소 이격은 3.034649ms였다. 고정 모델은 322/1,272를 재확인했다. 이전 최종 곡선은 38/101, 장시간 직선은 45/114였고, 마지막 성공 뒤 1초가 지나 정상 권한이 닫혔다. 직전 곡선 후보 2의 처음 20초만 사용한 고정 affine은 −10.238ppm에서 후속 94회 중 25회 포함, 53회 불교차였다.

새 독립 관측은 차량이 정지한 상태로 기존 SSH 경로에서 수행했다. 250ms 주기의 330.002초에 1,320개 교환을 얻었다. RTT p50/p95/p99/max는 1.376221/1.984451/2.080237/317.514340ms였고 최대값은 연결 시작 시점에 있었다. offset 교집합 중심이 −27.510599ms 이동했다. 이 중심에는 통신 지연의 비대칭이 포함된다. 모든 교환쌍의 단방향 인과 제약을 만족하려면 상대 진행률의 절댓값이 구간 중 적어도 114.145ppm에 도달해야 한다. 이는 필요 하한이다. Host의 TSC, NX의 arch_sys_counter에서 측정한 MONOTONIC 대 RAW 평균 기울기는 각각 +85.287/+37.951ppm이었다. 양쪽 NTP 및 동기화 상태가 켜져 있었다. 네 타임스탬프와 사용자 공간 RAW 표본만으로 장치별 물리 발진기 변화, NTP 보정량 및 경로 비대칭을 유일하게 분리할 수 없다.

## 모델 비교

아래 폭은 새 교환을 적용하기 **직전** 수신 시각의 예측이다. A는 첫 8개, B는 처음 20초, C/D는 직전 8개만 사용했다. E는 처음 8개로 시작해 원래 시간순으로 교집합을 갱신했다. A–D의 폐쇄 이후 표본 점수는 오프라인 진단에만 해당한다.

| 후보 | 재확인 / 이후 표본 | 폭 p50 / p95 / p99 / max (ms) | 실패 표본에서 마지막 성공 후 최장 (s) | 첫 1초 만료 (s) | Python CPU p50 (µs) |
|---|---:|---|---:|---:|---:|
| A 고정 offset | 199/1,312 (15.17%) | 2.942 / 2.942 / 2.942 / 2.942 | 252.001 | 32.501 | 0.57 |
| B 고정 affine, +13.397ppm | 198/1,241 (15.95%) | 2.689 / 2.689 / 2.689 / 2.689 | 260.751 | 70.251 | 0.61 |
| C 이동 offset | 1,312/1,312 | 3.089 / 3.640 / 3.726 / 3.816 | 0 | 없음 | 3.87 |
| D 이동 affine 기울기 범위 | 841/1,312 (64.10%) | 3.757 / 4.503 / 4.604 / 4.737 | 10.749 | 3.002 | 14.64 |
| E 진행률 제한 교집합 | 1,312/1,312 | 1.977 / 2.578 / 2.659 / 2.802 | 0 | 없음 | 5.04 |

C는 매번 offset이 일정한 작은 창에 고정 여백을 더한다. E는 진행률이 바뀌어도 이전 하한과 상한에서 가능한 변화량을 전파한다. 12ms(물리+staging)에 대한 E의 새 갱신 직후 추가 범위 p50/p95/p99/max는 1.391/1.993/2.074/2.217ms였다. 1,200ppm 진행률 가정은 12ms당 단방향 14.4µs에 해당한다. 각 교환의 범위 전파는 O(1), 원래 source generation 조회는 O(log G)이다. 고정 offset의 상태는 두 경계, C/D 창은 교환 8개, D의 연산은 창 길이의 제곱, B 초기 보정은 보정 표본 수의 제곱이다. 차량 C++에는 generation당 32바이트, 바인딩당 최대 65,536개(2MiB)를 미리 확보한다. 공간이 소진되면 권한을 닫는다.

두 번째 독립 관측은 10ms 간격, 305.001초, 30,472개 교환이었다. C++과 Python의 모든 갱신 결정과 정수 ns 경계가 일치했다. 30,465개 generation, 만료 0건이었다. 첫 관측 수집기 CPU user/system 0.101/0.059초, 두 번째 1.879/0.923초, 각각 최대 RSS 12,772KiB였다. 이 수치는 Host 수집기 프로세스에 해당한다. 이전 320초 원본은 네 번씩 묶어 측정했다. 9번째 표본에서 마지막 갱신 이후 1.003019초이므로 E가 폐쇄했다. 이전 차량 원본 8개는 모두 끝까지 재현했다. 직전 최종 빌드 5개에서 시간 범위 안의 양쪽 원본 wire 181,407쌍과 인과 부등식을 교차 검사했고 위반은 0건이었다. 유효 구간 밖의 records는 승인 근거에서 제외했다.

최종 갱신 주기와 같은 50ms 간격으로 실제 독립 관측을 한 번 더 수행했다. 305.001979초, 6,096회 중 초기 8회 뒤 재확인 6,088/6,088, generation 6,089개, 만료 0건이었다. 갱신 직전 폭 p50/p95/p99/max는 1.501/1.958/2.056/2.218ms, RTT는 1.682/1.990/2.074/287.068ms였다. C++과 Python의 결정 및 정수 경계가 전 행에서 일치했다. 원본 SHA-256은 `2bd1b0f821be1926511e9dc99715fe1aeec5ee003f2b70fc15d9207e9016c1e5`다.

## 변환과 검증 경계

세대별 하한으로 처음 취득한 센서 시각과 원래 Host sample을 결속한다. 같은 Wheel/HV를 다시 보낼 때 해당 취득 시각의 세대를 사용한다. NX는 자신이 송신한 Pong의 a/b/c와 실제 Host의 d를 대조해 별도로 모델을 갱신한다. UE에 전달하는 공유 메모리는 append-only이며 acquire로 읽은 개수가 snapshot이다. 입장·PrePhysics·사후 감사에서 원래 NX expiry와 stage 시점의 보수적 Host 기한을 비교한다. 과거 세대가 이미 부여한 기한은 연장할 수 없다. 원래 NX P05, parent, grant, credit은 NX 바이트를 보관한다. 정상 EV 정산은 원래 Host source와 물리값의 대응을 요구한다. 10ms 물리, 1ms 적분, 320 bin, 50Hz Controller, 2ms ECU, 4ms watchdog, 30ms HV, 2ms reserve, 기존 PI 및 경로를 사용했다.

실장된 E의 상·하한은 두 단조 시계의 상대 진행률 절댓값 ≤1,200ppm 및 선후관계가 진실이라는 조건부 경계다. 실제 기계의 순간 진행률에 대한 인증 상한은 이번 장비 관측으로 얻을 수 없다. 보존된 원본 교환과 알려진 참값 합성 시험이 검증 범위다.

## 후보별 실제 운용

1. 후보 1의 첫 연결에서 Host가 bounded profile을 요청했지만 기존 NX launcher의 환경 전달 목록에 선택값이 빠져 있었다. NX는 `clock profile mismatch`로 폐쇄했다. 주행 전 실패다. 수정 후 새 소스·설정 명세를 고정했다.
2. 후보 2(`e791e28f466b303a1d7ed4a897909acaf2f84a1d`)는 8초 직선 3/3을 통과했다. 30초 정속 첫 회차에서는 16.023초 동안 속도 대역을 유지하다가 frame 2474에서 보호로 전환했다. 네 타임스탬프 재확인은 40/40이었다. 직전 frame 2473에는 유효한 NX 명령이 적용됐다. proof 33394는 계보 검사에 성공했지만 12ms prospective 종료까지의 여유가 −0.665ms였다. 이전 부모를 대체한 proof 33404는 보호 선택 3.981ms 뒤에 도착했다. Drive의 HV dependency 고장은 Host 보호보다 18.534~20.123ms 늦었다. WAL에는 보호 물리를 포함해 4,900/4,900이 정산됐고, CARLA/NX 종료 코드는 0/1이었다. 이 회차 중 Host에서 Git 소스 아카이브 해시 작업도 실행됐다. 해당 작업의 CPU·I/O 영향은 분리 측정하지 못했다.
3. 33394는 마지막 재확인 472.985ms 뒤에 도착했다. 당시 각 방향으로 이미 전송된 원본 메시지를 추가 시각 증거로 대조하면 가능한 여유가 +0.034~+0.494ms였다. 이 사후 구간은 해당 명령의 수용 근거로 사용하지 않았다. 최종 후보는 bounded profile의 ping 간격을 500ms에서 50ms로 줄였다. 또한 발행 전 세대가 가상으로 예측했을 수 있는 모든 기한까지 적용하던 초기 보수값을, 실제로 투영한 원래 NX expiry별 최소 Host 기한으로 교체했다. 이미 부여한 기한은 연장할 수 없다. 독립 305초 원본을 5표본마다 재생한 6,095개 교환에서도 C++과 Python이 일치했다. 최종 후보의 30초 주행에서 이 변경이 33394와 같은 병목을 제거하는지는 미검증이다.

## 최종 동일 빌드의 물리와 종료

실행 소스는 `bbf09cc50647cd373677159957ae9430e6556b9b`다. 각 8초 회차의 대역 기준은 목표 0.5m/s ±0.05m/s이며 단기 plateau 요구는 500ms다. 표의 명령 여유는 실제로 stage된 원래 P05·parent·grant·credit의 제한 중 가장 빠른 exclusive expiry에서 1ns와 10ms 물리+2ms reserve의 NX 상한을 뺀 값이다. 폭은 같은 선택 시각의 모델 상한과 하한 차이다.

| 최종 회차 | 정상 명령 | 대역 유지 / 대역 MAE | 선택 여유 min / p1 / p5 / p50 (ms) | 폭 p50 / p95 / max (ms) | Host Plant / NX / UE 종료 | 종단 |
|---|---:|---|---|---|---|---|
| short01 | 473 | 0.610s / 0.03623m/s | 2.270 / 2.297 / 2.407 / 3.013 | 0.560 / 0.746 / 0.858 | 0 / 0 / −11 | FAIL |
| short02 | 472 | 0.610s / 0.03626m/s | 2.010 / 2.073 / 2.141 / 3.063 | 0.496 / 0.657 / 0.799 | 0 / 0 / 0 | PASS |
| short03 | 473 | 0.610s / 0.03620m/s | 1.914 / 1.950 / 2.041 / 2.901 | 0.494 / 0.660 / 0.786 | 0 / 0 / 0 | PASS |

이전 고정 profile의 단기 3회에 같은 stage 기준을 재적용했다. 각 회차의 min/p1/p5/p50은 0.964/0.979/0.992/2.089, 0.236/0.925/0.943/2.073, 1.212/1.243/1.263/2.118ms였다. 최종 build에서는 낮은 쪽 여유와 중앙값이 모두 증가했다. 실제 서로 다른 회차를 비교한 값에는 각 실행의 스케줄링 변동도 포함돼 있다.

세 회차 모두 800개 물리 프레임, 320-bin solver 및 EV/WAL 정산, 정상 감속·정차, HV-off·Complete와 EndAck가 확인됐다. 마지막 버스 전압은 각각 0.002584/0.002224/0.002583V였다. 차체 최고 0.47521m/s, 후륜 평균 최고 0.47585m/s로 과속은 없었다. 각각 clock 교환 166/167/167회, 만료·만료 명령 적용·감시 누락·4ms 위반·물리 skip·queue overflow·예상 밖 보호는 0건이었다. 실제 물리 simulation/wall 비율은 1.000297~1.000305였고 tick 간격 p99는 11.244~11.253ms였다. Host Plant CPU 평균은 8.85~9.41%, 최대 RSS는 12MiB였다. 별도 30,472행 C++ replay는 Host에서 약 0.04초와 최대 RSS 5,752KiB를 사용했다.

short01의 EndAck와 마지막 EV 정산 이후 UE 최종 GC가 `FEngineLoop::AppPreExit → StaticExit → UEdGraphNode::BeginDestroy`에서 주소 `0x29`를 읽다 SIGSEGV로 종료했다. NX, Host Plant 및 probe는 모두 0이었다. 이전 고정 프로파일에도 같은 함수·주소의 종료 실패가 기록돼 있다. 현재 기록으로 해당 pin의 최초 생성 또는 훼손 지점은 특정할 수 없다. 실제 예상 밖 프로세스 종료를 포함해 최종 8초 인수는 2/3이다. 30초 직선·곡선·속도 확대·300초 정속은 최종 빌드에서 A 선행 조건으로 차단됐다.

## 판정

| # | 항목 | 결과 | 근거 |
|---:|---|---|---|
| 1 | 기존 bridge 실패 원인 | PASS | 이전 교환의 고정 범위 거절과 1초 만료 재현 |
| 2 | 실제 시계 원본 분석 | PASS | 과거 독립 및 8개 차량 원본, 신규 독립 측정, RAW 비교 |
| 3 | 후보 모델 비교·선정 | PASS | 순방향 holdout, C/D의 가정과 폭, E의 조건부 경계 및 비용 비교 |
| 4 | 시간 변환 계약 | PASS | 원래 교환·범위·역변환·세대·미래 물리·폐쇄 조건 정의 |
| 5 | timestamp·expiry 보존 | PASS | 합성 경계 및 최종 세 회차 원본 P05·보존 source·Host cap·EV 대조 |
| 6 | 독립 replay·합성 | PASS | Python 8개 시험, C++ epoch·역함수·기한·동시 snapshot, 독립 구현 대조 |
| 7 | 5분 이상 독립 관측 | PASS | 330.002초 및 305.001초 연속 원본, 추가 50ms 관측 |
| 8 | 차량 Runtime 통합 | PASS | 양쪽 echo·sensor 검증, UE prospective/PrePhysics, 3회 실제 적용 및 정산 |
| 9 | 8초 직선 3/3 | FAIL | 주행·정차·EndAck 3/3, 전 프로세스 정상 종료 2/3 |
| 10 | 30초 정속 직선 3/3 | BLOCKED | 최종 A 미통과. 이전 후보 한 회는 16.023초 후 보호 |
| 11 | 0.5m/s 곡선 3/3 | BLOCKED | 최종 B 선행 조건 미충족 |
| 12 | 1.0·2.0m/s 직선·곡선 | BLOCKED | K5 미통과 |
| 13 | 300초 실제 정속 주행 | BLOCKED | K5·속도 확대 미통과 |
| 14 | 기존 기능·안전 회귀 | PASS | native 1,711/1,711, wire 4/4, WAL 6/6, M4 기존 15/16 재현 |
| 15 | R3 종료 | FAIL | 최종 정상 종료 반복과 장기·곡선 인수 미충족 |
| 16 | M12-2R 잔여 | OPEN | UE 종료 원인 규명, 같은 실행물에서 순서대로 A/B/C, 속도 확대·300초 인수 |

R2와 기존 R4·Reference의 기존 판정을 유지했다. 이번 회차에는 신규 고장 주입을 수행하지 않았다. 첫 baseline native 병렬 실행에서는 physical watchdog 단위 시험 하나가 실패했고 전체 직렬 재실행 및 최종 소스의 전체 직렬 실행은 각각 1,711/1,711이었다. M4의 단일 실패는 기존 `TransportTraceCorrelatesOriginalAuthorityWithoutChangingPhysicalResponse`였다. 모델/GRU 자산 검사 결과는 `ASSET_HASHES_MATCH`이며 Git LFS 대상 35개와 두 사용자 파일의 SHA-256이 일치했다.

## 실행물·원본·재현

| 최종 고정 항목 | SHA-256 |
|---|---|
| 실행 소스 경로 묶음(Git tar, 아래 경로와 순서) | `7cd1dcfa10fe4a64c6cb2b3d3b1cbc3714003f606bf5f5006c9c8decd0648acb` |
| Host Plant | `335f4b9bb916b966fe7eff94cd9b26f0268b63efb1c499380cec9c059fc2f70d` |
| NX adapter | `7e7e72a3ff3169cf675d3bc9c20e71c731557cb2f8ce0958da6a91b22ed70118` |
| UE module | `52914f664ee7eb2d7ecef397c9c1df8908895050d7377d7826c699d7363cbd31` |
| launcher / runtime.env | `1fd1352502a591cb76867c750bdb7dd8d20866017040400a5640e9900b02c4c9` / `24969d34dbc3e81da78a296a7c2d6bd31a8defe8d734d2883662af4ae4e1ff85` |
| Clock header / controller 적용 소스 | `e4fd12c7f7d355d0febc41ef0fe8a5a8edd909691c35b8bddeb1300849856099` / `7d86332fa268ea783d47d86689c2e1e1aa786a90e49e391195bbd67dabf01949` |
| 각 회차 후 복원된 원래 UE module | `099f15274e768049c774166b17eb55838e672f9098f7d9e9f89aeddab6f81134` |

Host 증거 루트는 `/e/stratadrive-m12-clock-80b00dec`다. 독립 표본은 `independent.csv`, `independent-dense.csv`, `independent-50ms.csv`에 있다. 후보별 `candidate{1,2,3}/raw`, `retained`, `host.sha256`, `nx.sha256`, `runtime.env` 및 `source.commit`을 보존했다. NX 원본은 `/home/jetson/stratadrive/m12-2r-164048f5/results/m12k*`이다. 최종 회귀·원본 재감사는 `final/`, 최초 병렬 회귀는 `regression/native-first.log`에 있다. 표의 실험은 기존 250ms 및 10ms 관측 원본 SHA-256 `30285be71ef24b7501b0826ccde15c549cb33057d163f395d88816d58ebfadc1`, `dc6c036eb105d2c98a7386a2b28eb866f819ba2edaf6124fba50ac256d64a292`에 결속된다. 캠페인 시작 전 여유는 Host 증거 볼륨 52GiB, spool 3.1GiB, WAL 4.1GiB, NX 51GiB였다. 각 회차 종료 후 WAL/spool은 파일별 SHA-256을 확인해 증거 볼륨에 보존했다. 300초 물리 주행의 기존 예상 원본 크기는 약 13.2GB다.

다음은 저장소 루트에서 실행하는 독립 재현 명령이다. 실행 디렉터리와 원본 CSV는 새 이름을 사용한다.

```bash
raw=/e/stratadrive-m12-clock-80b00dec
old=/e/stratadrive-m12-6175f3e6
out=$(mktemp -d)
python3 deploy/m12_2r/clock_acceptance.py "$old/clock-survey.csv"
python3 deploy/m12_2r/compare_clocks.py "$raw/independent.csv" "$old/clock-survey.csv" "$old"/candidate*/raw/*/trial/native-clock.csv > "$out/models.json"
python3 deploy/m12_2r/test_bounded_clock.py -v
g++ -std=c++17 -O2 -Wall -Wextra -Werror deploy/m12_2r/clock_probe.cpp -o "$out/clock_probe"
g++ -std=c++17 -O2 -pthread -Wall -Wextra -Werror deploy/m12_2r/test_clock_inverse.cpp -o "$out/inverse"
"$out/inverse"
python3 deploy/m12_2r/verify_clock_probe.py "$out/clock_probe" "$raw"/independent*.csv
python3 deploy/m12_2r/observe_clock.py "$out/new-50ms.csv" --seconds 305 --period-ms 50
trial="$raw/candidate3/raw/m12k3-short03"
python3 deploy/m12_2r/audit_integrated.py "$trial"
python3 deploy/m12_2r/audit_stability.py "$trial" --ticks 800 --plateau-ms 500
python3 deploy/m12_2r/selected_clock.py "$trial"
python3 deploy/m12_2r/endurance_metrics.py "$trial"
python3 deploy/m12_2r/timing_contract.py "$out/timing" "$trial"
python3 deploy/m12_2r/clock_wire_replay.py "$raw"/candidate3/raw/*
python3 deploy/m12_2r/inspect_interrupted_release.py "$raw/candidate2/raw/m12k2-long01"
GIT_LFS_SKIP_SMUDGE=1 git archive bbf09cc50647cd373677159957ae9430e6556b9b -- central deploy/m12_2r interfaces simulation/runtime tests/integration/someip tests/integration/carla/m7_1g tools/carla/m7_nodrive | sha256sum
```

기존 승인된 Host/NX 환경에서 새 절대경로를 지정하면 별도 checkout과 동일 실행물의 해시를 검증한다. 재현 준비는 실제 `repro-check` 디렉터리에서 통과했다. 실행 소스를 보존한 checkout을 사용해 이후 보고서·감사 변경과 구분한다. 기존 회차와 겹치지 않는 인덱스로 물리 시험을 재현할 수 있다.

```bash
raw=/e/stratadrive-m12-clock-80b00dec
new="$raw/repro-$(date +%Y%m%d-%H%M%S)"
bash deploy/m12_2r/prepare_clock_replay.sh "$raw/candidate3" "$new"
(cd "$new/source" && bash "$new/seal/run" short 91)
```
