# M12-2R R3 정상 종료, 갱신 여유 및 R4 주입 시험

기준 커밋은 `38a70e7f`이다. 격리된 Host CARLA와 Orin NX의 8개 ECU를 사용했다. NX는 MAXN과 동적 클록을 유지했다. 아래의 정상 반복 판정은 0.5m/s 직선, 8초, GUI OFF에서 얻었다. 원래 r3j/k/l 및 M4 실패 기록은 유지한다.

후속 정상 운용 시험에서 동일 빌드의 8초 및 30초 직선은 각각 3/3을 통과했다. 곡선과 전체 R3 판정은 후속 보고서에 기록했다. [M12-2R 정상 운용 검증](m12-normal-runtime.md)

## 최종 인수 판정

**R2 PASS, R3 FAIL.** 정상 운용 바이너리의 8초 주행과 종단 종료는 3/3이었다. Leaf 재가입 변경까지 포함한 최종 NX 바이너리에서는 첫 8초 회차가 통과했고 두 번째 회차가 구동 전 Power 서비스 연속성을 잃었다. 정상 운용 바이너리의 30초 정속도 첫 회에 성공한 뒤 두 번째 회차의 정상 주행 중 보호로 전환됐다.

| 항목 | 판정 | 실제 시험 범위와 결과 |
|---|---|---|
| S1 정상 종료 및 큐 | PASS | 정상 Complete 도달 후 `drain-short01–03` 및 최종 NX의 `m12final-short01`에서 8개 ECU와 Plant, UE, NX fixture 정상 종료. End/EndAck·마지막 durable frame 일치, 미결 token 대조, overflow 0 |
| S2 명령 갱신 강건성 | FAIL | 정상 단기 3회와 추가 지연 단기 1회 성공. 장시간 frame 3524의 첫 유효 후보가 원래 구간 수용 기한을 0.439ms 넘김 |
| S3 8초 정상 주행 3/3 | FAIL | 정상 운용 바이너리 `b08721ad`에서 3/3. 최종 재가입 포함 바이너리 `6e3c0185`의 첫 회 통과, 둘째 회 Power 서비스 상실 및 watchdog 결손. 최종 동일 빌드 3/3 미달 |
| S4 30초 정속 3/3 | FAIL | `drain-long01` 연속 30.320초 및 정상 정차. `drain-long02` 연속 17.300초에서 중단. 이 원인에 대한 변경 없이 셋째 회차를 반복하지 않았다 |
| S4 곡선 및 2m/s | BLOCKED | 기존 M8 경로·제어기 입력과 감사기는 준비됨. 30초 직선 3/3 선행 조건 미충족 |
| S4 5분 지속 실행 | BLOCKED | 30초 반복 및 기본 곡선 통과 필요 |
| R4 주행 중 고장 보호 | PASS | 14개 독립 CARLA 회차. 실제 구동 중 주입부터 네 바퀴·차체 정지와 100개 물리 구간 유지, 각 회차 800개 정산 |
| R4 전체 분산 재가입 | OPEN | 실제 NX에서 Central·두 Zone·다섯 Leaf 교체를 SimpleVehicle로 검증. 보호 후 동일 CARLA actor의 새 application, 8-role 재승인 및 정상 재주행 미실증 |
| R5 GPU 동시 부하 | BLOCKED | R3 및 R4 종단 재가입 선행 조건 미충족. M960 shadow와 GUI 동시 부하 미실행 |
| R6 지속 실행 | BLOCKED | 5분 종단 운용 미실행 |
| R7 기능·안전 회귀 | PASS | 기준 대비 신규 실패 0. native 1,711/1,711, wire 4/4, WAL 6/6, M4 15/16의 기존 실패 1건 유지 |
| M12-3 정식 착수 | BLOCKED | R3 장시간 반복 및 R4 전체 재가입 인수 필요 |

### 동일 장비에서 측정한 정상 운용

표의 여유는 ms 단위의 min/p1/p5/p50이다. 전체 정상 후보는 Host 수신 시각의 span을 사용한다. 실제 선택 하한은 선택한 권한에 대해 수신 이후 stage까지의 시간을 반영한다. 짧은 회차의 운용·감속별 분포와 지연 재생 결과는 `drain-short*-margins.json`, `drain-delay01-margins.json`에 있다. 음수 후보도 전체 분포에 포함한다.

| 회차 | 정상 / 정차 유지 구간 | 연속 목표 대역 | 전체 정상 후보 여유 | 실제 선택 여유 하한 | 실제 UE / NX |
|---|---:|---:|---|---|---|
| drain-short01 | 476 / 243 | 0.659923s | −7.888 / −6.566 / −5.713 / −1.211 | 1.504 / 1.557 / 1.585 / 2.066 | 0 / 0 |
| drain-short02 | 476 / 244 | 0.659997s | −7.482 / −6.415 / −5.493 / −1.006 | 1.046 / 1.111 / 1.140 / 2.138 | 0 / 0 |
| drain-short03 | 476 / 242 | 0.660000s | −7.267 / −6.257 / −5.318 / −0.757 | 0.948 / 0.988 / 0.994 / 2.204 | 0 / 0 |
| drain-delay01 | 478 / 240 | 0.659997s | −8.503 / −7.260 / −6.691 / −2.093 | 0.713 / 0.734 / 0.792 / 1.840 | 0 / 0 |
| drain-long01 | 4,278 / 540 | 30.320005s | −8.027 / −6.936 / −5.886 / −1.141 | 1.049 / 1.146 / 1.174 / 2.088 | 0 / 0 |
| m12final-short01 | 477 / 241 | 0.650000s | −7.500 / −6.967 / −6.216 / −1.506 | 1.523 / 1.530 / 1.540 / 2.075 | 0 / 0 |
| m12final-short02 | 0 / 0 | 0s | 정상 후보 없음 | 정상 선택 없음 | −11 / 1 |

`drain-short03`의 실제 선택 하한 min/p50은 가속 304개에서 0.948/1.005ms, 목표 부근 48개에서 0.983/1.001ms, 감속 124개에서 2.009/2.211ms였다. 같은 기록의 release를 고정해 전달만 0/250/500/1,000µs 늦춘 재생에서는 476개 중 476/475/475/454개가 후보를 보유했다. 아래의 실제 지연 주입은 새 폐루프에서 별도로 측정했다.

기존 r3j/k/l의 NX fixture는 3회 모두 1이었고 r3l은 감속 중 보호로 넘어갔다. 새 8초 회차의 최고 차체 전진 속도는 0.49294–0.49296m/s, 정상 최대 토크는 146.8Nm, 물리 진행 중 simulation/wall은 1.00023–1.00045배였다. 0.5m/s 목표 대역에 머문 시간은 기존과 같은 약 660ms다. `drain-delay01`은 정상 Output 7,961개에 250µs 지연을 요청했고, relay가 측정한 실제 지연의 min/p50/p99/max는 0.258/0.596/0.778/1.200ms였다. 이 회차의 800개 전 구간에서 예상 밖 보호가 0이었다.

성공한 장시간 회차의 정속 MAE는 0.005788m/s, 대역 내 최대 절대 오차는 0.049964m/s였다. 가속 시 최고 속도 0.587784m/s에는 17.56% 오버슈트가 포함된다. 실제 4,899개 tick 간격의 p50/p95/p99/max는 10.000/10.946/11.403/11.809ms, 10ms 초과 간격은 2,361개였다. 절대 격자 skip은 0이었다. 물리 진행 중 1.00007배, bind부터 원본 내보내기·종료까지 포함하면 0.29856배였다. 실제 선택된 원래 command age의 p50/max는 6.804/7.581ms, Actual age는 6.723/6.875ms였다.

중앙/Front/Rear의 일반 RX high-water는 3/2/3, authority high-water는 4/3/4로 lane 용량은 8이었다. 한 코어를 100%로 본 평균 CPU 사용률은 UE 21.9%, Host Plant 8.4%, NX Central 58.3%, Front 41.2%, Rear 34.6%, Plant 26.3%, Steering 14.6%, Brake 14.6%, Drive 17.0%, BMS 13.2%, Power 12.7%였다. Host UE RSS 증가량은 19,529,728바이트, Plant는 1,310,720바이트였다. NX 각 프로세스 RSS 증가량은 131,072–786,432바이트, 수집 원본은 2,001,036,343바이트였다. NX 최고 CPU/GPU 온도는 60.0/57.875°C, 입력 전력 평균/최고는 8.962/9.432W였다. 프로세스별 표본과 큐별 최대치는 `drain-long01-metrics.json`에 있다.

### 두 번째 장시간 회차의 최초 실패

`drain-long02`의 마지막 정상 frame은 3523, 첫 보호 frame은 3524였다. 정상 2,869개 구간, 목표 대역 연속 17.300초를 기록했다. 단일 epoch의 원본 token 13030에 대해 Central의 grant 생성에서 SDK send-begin까지 1.327ms, Rear SDK rx-enter까지 3.079ms, Rear Zone 수신까지 3.232ms, Central 결과 수신까지 3.966ms가 걸렸다. 새 할당은 일치하는 실제 grant 회신을 받은 뒤 생성됐다. 이 중 Central SDK 송신 큐 등록부터 send-begin까지는 1.312ms였다. 당시 같은 송신기에서 7개 role credit을 발행했다. 송신 스레드의 선점 주체는 이 기록으로 식별할 수 없다.

원래 50Hz 부모 1434를 참조한 세 actuator 명령 2869의 생성은 NX 45100688535836ns였다. proof 49440은 세 Actual 모두 취득이 명령 생성보다 0.660ms 앞섰고, proof 49441에는 Brake의 이전 취득이 남았다. 도착 시 시간 여유는 각각 +0.704/+0.172ms였으나 P05 인과 조건을 충족하지 못했다. 세 Actual이 명령 이후 실제 취득을 참조한 첫 proof 49442는 Host 914861206763578ns에 도착했다. 부모의 원래 30ms 기한이 세 명령에 전파돼 물리 10ms, staging 2ms, clock 상한을 적용한 여유는 −0.439ms였다. 직전 적용 권한은 Host 914861209185888ns에 만료됐고, 독립 보호 선택은 914861209597994ns였다. 다음 부모 1435를 가리키는 첫 Front command는 보호 선택 6.146ms 후 도착했다. 세 Leaf가 일치했을 때에는 이미 서비스와 credit mask가 떨어졌다.

NX Drive fault는 Host 보호보다 8.527–10.948ms 늦었다. 이후 Plant 연결이 끊겼고, 정상 horizon 4,900개 중 엔진 receipt·solver 3,440개, 엔진 settlement 및 SQLite receipt·settlement 각 3,439개를 보존했다. SQLite `drained=0`, UE 종료 130, NX fixture 1이었다. Host bounded WAL producer의 64-entry 큐가 가득 찼고 writer 자체 예외는 관측되지 않았다. 마지막 WAL 실패와 주행 중 최초 권한 상실은 약 490개 frame 떨어져 있다. 장치 자체의 I/O 지연과 writer 스케줄 지연을 나누는 자료는 없다. 중단으로 최종 trace export가 비어 있어 최초 실패 재현에는 원래 엔진 spool, 양단 wire, 실제 제동 CSV, 읽기 전용 WAL을 사용한다.

### 최종 재가입 바이너리의 정상 주행 재검증

두 회차 모두 `STRATADRIVE_M12_NX_BUILD=build-leaf-final`, 동일 UE·Plant, 같은 800 tick 및 500ms 정속 요청으로 실행했다. 첫 회는 800개 전 구간을 정산하고 모든 운용 감시 및 terminal drain을 통과했다. 둘째 회에서 실제 NX proof 1278의 초기화 완료 mask는 255였고 service mask는 255에서 191로 바뀌었다. 정상 구동에 진입하기 전 Power(bit 6)가 빠졌다. 이 패킷의 NX 조립 시각은 46228054553224ns였고 Host는 실제 수신 약 1µs 뒤인 915988558161104ns에 보호를 선택했다. 이전 정상 주행의 부모 command span 부족과 다른 경로다.

Power owner의 slot 462는 NX 46228049087116ns에 끝났다. slot 463에는 요청·실행 기록이 없고 4ms deadline은 46228054980430ns, 독립 monitor의 검출 시각은 46228055273925ns였다. 다음 실제 실행 기록은 slot 465에서 시작한다. 이후 Rear watchdog도 결손을 기록했다. 호스트의 추가 부하나 특정 선점 스레드가 원인이었다고 판정할 scheduler trace는 없다. 구동 전 보호 이후에도 CARLA 물리·320-bin solver·EV는 800/800, 격자 skip·만료 적용은 0이었다. NX fixture는 1, UE는 종료 시 `FQueuedThreadPoolBase::Destroy → FSafeRecyclableEvent::Trigger`에서 SIGSEGV(−11)였다. `trial/native-detection.csv`, 양측 wire, `nx/rear-1-power.watch.csv`, `nx/rear-1-power.watch.json`, `runtime/server.log`에 원본이 있다. 정상 Complete에 도달한 첫 회차와 이 실패 회차를 모두 보존했다.

### 최종 원본 및 재현

| 자료 | 위치 |
|---|---|
| 최신 Host 실제 회차 | `/d/shin/StrataDrive/build/m12-stable/raw/` 아래 `drain-short01–03`, `drain-delay01`, `drain-long01–02`, `m12final-short01–02` |
| Host NVMe의 회차별 WAL | `/home/alswoghd/stratadrive-38a70e7f/wal/<회차>/native-ev.sqlite` |
| NX 실제 회차 | `orin:/home/jetson/stratadrive/m12-2r-164048f5/results/<회차>/` |
| 회귀·재가입·고장 원본 색인 | `/d/shin/StrataDrive/build/m12-stable/` 아래의 `reference-f01`, `fault-*`, `component-*`, `rejoin-setup-*`, `leaf-isolated-*06` |
| r3j/k/l 보존 원본 | `/home/alswoghd/stratadrive-r3-38d34401/`, 저장소 내 색인 `build/m12-r3/` |

종단 정상 회차의 UE 모듈은 `667b9dc305985ce8a8224b9711ab6436edb22709afeeeb8422dce51a8e8fce05`, Host Plant는 `b6dd9437dcd2f4c8809757821f778c460fe475dbed3b7afc9a9572cc3b00f25c`, NX adapter는 `b08721ad5c34566a1da43e3ad6af742f4f34d982d2404b4511fa5913b74f1697`이다. 개별 Leaf 재가입에 사용한 NX 바이너리는 별도이며 해시는 아래 재가입 표에 있다. 마지막 회차 후 설치된 UE 모듈을 직접 해시해 원본 `099f15274e768049c774166b17eb55838e672f9098f7d9e9f89aeddab6f81134`와 대조했다. 마지막 확인 시 Host NVMe 여유는 8.7GiB, /d 15GiB, /e 70GiB, NX 56GiB였다. 보드에서 직접 읽은 MAXN, CPU schedutil, GPU governor 및 306–918MHz 설정 범위는 `verified-nx-power.txt`에 있다.

아래 명령은 저장소 루트에서 실행한다. 실제 실행에는 이 장비에 보존된 launcher가 시험용 모듈 설치·복원과 새 회차 디렉터리 생성을 맡는다. 각 실행은 새 이름을 사용한다. 장시간 회차는 4,900 tick의 전체 horizon 중 30초를 정속에 할당한다.

```bash
export STRATADRIVE_M12_GAME_PRIORITY=10 STRATADRIVE_M12_TUNNEL_PRIORITY=8
export STRATADRIVE_M12_WAL_ROOT=/home/alswoghd/stratadrive-38a70e7f/wal
STRATADRIVE_WALL_TICKS=800 STRATADRIVE_PLATEAU_MS=500 bash build/m12-stable/run-deferred NEW_SHORT
STRATADRIVE_WALL_TICKS=4900 STRATADRIVE_PLATEAU_MS=30000 bash build/m12-stable/run-deferred NEW_LONG
STRATADRIVE_PROOF_DELAY_US=250 STRATADRIVE_WALL_TICKS=800 STRATADRIVE_PLATEAU_MS=500 bash build/m12-stable/run-deferred NEW_DELAY
STRATADRIVE_M12_NX_BUILD=build-leaf-final STRATADRIVE_WALL_TICKS=800 STRATADRIVE_PLATEAU_MS=500 bash build/m12-stable/run-deferred NEW_FINAL_SHORT
python3 deploy/m12_2r/audit_repeats.py build/m12-stable/drain-short{01,02,03} --ticks 800 --plateau-ms 500
python3 deploy/m12_2r/audit_stability.py build/m12-stable/drain-long01 --ticks 4900 --plateau-ms 30000
python3 deploy/m12_2r/endurance_metrics.py build/m12-stable/drain-long01
python3 deploy/m12_2r/inspect_interrupted_release.py build/m12-stable/drain-long02
```

R4의 14개 보존 원본을 현재 `audit_fault.py`로 다시 감사한 전체 결과는 `build/m12-stable/verification-r4-moving.json`에 있다. 주입 시점의 최저 차체 전진 속도는 0.1760m/s였다.

최종 회귀 로그는 `verification-native.log`, `verification-m4.log`, `verification-wire.log`, `verification-wal.json`이다. 기존 M4 실패 이름은 `M4AsyncRuntime.TransportTraceCorrelatesOriginalAuthorityWithoutChangingPhysicalResponse`다. 새 실제 Reference F01은 1,300구간 및 ARM64 216/216을 기록했다. 기존 M11 F04 4204 seed 11·29는 `/e/StrataDrive-m11-5-following/f04-{11,29}-4204`의 봉인 원본을 다시 감사해 각각 2,301 frames와 native replay 일치 416개를 확인했다. 기존 Reference 4회와 M12-2B 보호 4회도 봉인 원본을 재감사했다. M960·GRU 해시, 4202/4204 decoder 및 Git LFS 35개를 확인했다. 사용자 작업 파일의 SHA-256은 `docs/test-plan/artifact-storage.md`가 `05c4077c4a5e40d6ea5fa2dce1cb8c778f0c0cab1f6ba60f7786bab82dad9caf`, `tools/m10_quality_shadow_trial.py`가 `24ed2eed3893996a952f8a968ebb9abbf744cd12be617762acad1b9f662e00ad`다.

## 정상 정차부터 종료까지

정상 정차 이후 Central은 정차 lease와 HV 차단을 유지한다. Zone과 Leaf는 새로운 구동을 발행하지 않고 실제 정차 선택과 상태를 계속 서비스한다. 마지막 물리 receipt와 EV 정산이 WAL에 기록된 뒤 Host는 frame·durable frame·count를 담은 End를 보낸다. NX는 자체 수신 frame과 개수를 대조한 뒤 EndAck를 반환한다. Supervisor는 그 이후에만 운용 종료를 요청한다. 수신자는 정상 권한을 닫은 뒤 bounded 큐를 계속 소비하며, transport join 후 evidence를 마감한다. watchdog은 첫 물리 release 이전부터 마지막 물리 acquisition까지 독립적으로 검사한다.

| 회차 | 정상 구동 구간 | 정상 정차 유지 | Host 독립 보호 | 물리·solver·EV | Host launcher / NX fixture |
|---|---:|---:|---:|---:|---|
| r3j | 478 | 62 | 174 | 800 | 0 / 1 |
| r3k | 478 | 60 | 178 | 800 | 1 / 1 |
| r3l | 394 | 0 | 317 | 800 | 0 / 1 |
| stable04 | 476 | 241 | 0 | 800 | 0 / 0 |
| stable05 | 476 | 240 | 0 | 800 | 0 / 0 |
| stable06 | 476 | 238 | 0 | 800 | 0 / 0 |
| stable07-delay | 477 | 238 | 0 | 800 | 0 / 0 |

stable04–06은 독립 세션이다. 세 회차에서 Host Plant와 ARM64 adapter 해시는 각각 `50ba999fd2f81623ebbf146ae193e74ba7e0397ad74254fced68cdf2e52f726d`, `71764feadad057ef96cf8b6c23ca0de43f39d9627a534f5da71c82f0333b1e33`이다. 원본 SDK 큐 용량은 lane당 8이다. 예상 밖 보호·만료 적용·overflow·skip은 0, 9개 프로세스 각각의 2ms owner/monitor 격자 누락과 4ms 위반도 0이었다. 각 회차는 660ms 동안 속도 대역을 유지했고, 최고 속도 0.49294–0.49303m/s, 최고 정상 토크 146.8Nm, active simulation/wall 1.00040–1.00047이었다. Complete 뒤 안전 정차 유지 시간은 각각 약 1.794, 1.812, 1.760초였다.

## 명령 수용 시간

r3l에서 NX 34597208648921ns에 발행된 권한의 최초 제한은 SteeringActual이었다. 원래 source 34597202651263ns의 30ms 경계가 grant 477과 세 actuator command 394에 전파됐다. proof 8128/8129/8130의 10ms 물리와 staging을 포함한 여유는 각각 −0.137/−0.820/−1.225ms였다. Central은 다음 grant를 기다린 뒤 새 wheel을 기다렸고, 다음 command를 34597215457981ns에 만들었다. Drive의 이후 HV dependency age 30.011ms는 별도 후속 관측이다.

실제 새 바퀴 취득 때 Drive body를 실행하고 Power body를 연속 취득 사이에서 실행한다. 각 body는 원래 입력·부모·grant 유효기간과 P05를 검사한다. 5ms actuator 기본 작업, 50Hz Controller, 10ms 물리·320 bins, 1ms actuator, 2ms staging·4ms watchdog 및 30ms HV 제한을 유지했다. 전체 후보의 여유는 Host 도착 시점 기준이고, 선택 여유는 실제 stage 가능한 마지막 시각까지 소비된 시간을 뺀 보수적 하한이다.

| 회차 | 전체 후보 min / p1 / p5 / p50 (ms) | 실제 선택 min / p1 / p5 / p50 (ms) |
|---|---|---|
| r3j | −7.420 / −6.419 / −5.412 / −0.861 | 2.005 / 2.071 / 2.098 / 3.369 |
| r3k | −7.137 / −6.627 / −5.705 / −1.101 | 1.869 / 2.052 / 2.162 / 3.425 |
| r3l | −300.021 / −258.036 / −88.233 / −2.204 | 0.652 / 1.205 / 1.811 / 2.199 |
| stable04 | −7.404 / −6.898 / −5.799 / −0.747 | 1.705 / 1.808 / 1.835 / 3.453 |
| stable05 | −8.050 / −7.120 / −6.005 / −0.675 | 1.694 / 1.711 / 1.727 / 3.419 |
| stable06 | −7.735 / −6.913 / −5.648 / 0.002 | 2.341 / 2.349 / 2.359 / 3.456 |
| stable07-delay | −9.014 / −7.790 / −6.575 / −1.549 | 1.413 / 1.725 / 1.821 / 2.873 |

각 회차의 `*-margins.json`에는 전체 및 속도 대역·감속 histogram과 고정 gate에서 0/250/500/1000µs 지연 재생 결과가 있다. 실제 별도 지연 회차에서는 private relay가 정상 Output 7,944개를 지연시켰다. 설정 250µs, 실측 min 0.258, p50 0.585, p99 0.798, max 0.995ms였다. 짧은 profile에서 입증한 여유이며 장시간 및 미래 지연에 대한 보장 범위는 별도로 판정한다.

## 실제 고장 주입

각 회차는 정상 토크와 회전 중인 바퀴를 확인하고 한 종류의 장애를 발생시켰다. 주입 시 차체 속도는 약 0.178m/s였다. 시간은 실제 주입부터의 ms이다. Host 보호 판정은 전체 800개 물리/EV 구간, 실제 네 바퀴 토크, 1MPa 압력, 차체의 선·각속도 및 sleep, 마지막 100구간의 동일 위치·방향을 검사한다.

| 회차 | 검출 | 권한 폐쇄·보호 선택 | 실제 토크 0 | 1MPa | 정지 | 판정 |
|---|---:|---:|---:|---:|---:|---|
| fault-link | 0.046 | 0.472 | 8.636 | 208.634 | 619.331 | PASS |
| fault-actuation | 15.233 | 15.233 | 15.748 | 218.750 | 629.311 | PASS |
| fault-actual | 9.385 | 9.385 | 9.987 | 218.993 | 619.586 | PASS |

각 시험에서 최초 103개 정상 구간 이후 보호를 선택했다. 끊어진 정상 세션의 Host Plant/NX 종료 1과 독립 보호 물리 판정은 각각 기록했다. 정상 EndAck는 그 세션에서 성립하지 않았다.

## 원본 및 재현

Host 원본은 `/home/alswoghd/stratadrive-38a70e7f/<회차>/`, 작업 트리의 결과 인덱스는 `build/m12-stable/`이다. NX 원본은 `orin:/home/jetson/stratadrive/m12-2r-164048f5/results/<회차>/`에 있다. Host의 `trial/trace.jsonl`, `native-wire.bin`, `native-clock.csv`, `native-ev.sqlite`와 NX의 `carla-wire.bin`, `carla-sensors.csv`, 원래 SDK/P05 및 각 `*.watch.csv`를 대조한다. 원래 timing은 `build/m12-r3/`에 있다. 설치 및 복원 해시는 회차별로 기록했다. 복원 대상 SHA-256은 `099f15274e768049c774166b17eb55838e672f9098f7d9e9f89aeddab6f81134`이다.

```bash
source build/m12-2-host/local.env
export M12_REMOTE_PLANT="$PWD/build/m12-2r-cont/native/tests/integration/carla/m7_1g/m12_remote_wall_plant"
bash deploy/m12_2r/run_integrated.sh orin stratadrive/m12-2r-164048f5 "$NEW_HOST_OUTPUT" "$NEW_LABEL"
python3 deploy/m12_2r/audit_stability.py build/m12-stable/stable04
python3 deploy/m12_2r/audit_fault.py build/m12-stable/fault-actual
python3 deploy/m12_2r/timing_contract.py "$NEW_TIMING_OUTPUT" build/m12-stable/stable04
python3 deploy/m12_2r/release_margins.py build/m12-stable/stable04 "$NEW_TIMING_OUTPUT/stable04"
```

실행 전 `tools/carla/m7_nodrive/build_endurance.py`로 해당 시험 모듈을 빌드·설치하고 종료 시 같은 output으로 `--restore`를 실행한다. `build/m12-stable/run`, `run-long`에는 이 장비의 실제 설치·복원 명령과 경로가 있다. 독립 회차마다 새 출력 디렉터리를 쓴다.

## 장시간 profile 및 회귀

`STRATADRIVE_WALL_TICKS`와 `STRATADRIVE_PLATEAU_MS`로 물리 길이와 연속 정속 시간을 각각 지정한다. 950 ticks를 넘는 profile은 CARLA receipt·solver·P05 ingress, Host/NX wire, Leaf/SDK trace와 watchdog 원본을 bounded writer로 기록한다. 각 watchdog의 절대 slot과 4ms 기한은 계속 증가한다. ring에는 최근 완료 시각만 보관하고 원본 시작·종료·CPU·wake target은 별도 파일에 쓴다. 완료 시 디스크 오류·개수·순서를 검사한다. `resources.csv`, `nx/resources.csv`, `nx/tegrastats.log`는 프로세스별 CPU/RSS 및 보드 전력·온도를 담는다. NX의 일부 타 UID 프로세스는 쓰기 바이트를 열람할 수 없어 해당 열이 비어 있다.

- spool-smoke-drive에서 UE 순차 기록과 800구간 재생을 확인했다.
- plateau01은 456개 정상 구간 후 실패했다. SDK evidence producer가 선점된 뒤 오래된 reservation cursor에서 최신 read cursor를 빼면서 허위 포화를 보고했다. 실제 transport overflow 시각은 0이었다. cursor를 다시 읽고 원래 용량과 실제 포화 판정을 유지했다.
- plateau02는 정상 구동 1,528구간, 최고 0.588m/s였다. 3,800개 구간 모두 물리/EV가 일치했지만 30초 정속에 실패했다. frame 2041의 proof 27084에 이어 proof 27104가 Host에 도착했을 때 원래 command·grant의 여유가 46.607µs뿐이었다. Front 명령 생성 이후 Rear 거래 발송까지 5.60ms가 걸렸고, 그 동안 실제 SDK 송수신과 원래 Front 성공 회신을 기다렸다. Host 독립 제동이 먼저 선택됐고 Front 보호 및 Drive code 14가 뒤따랐다. 당시 Drive HV dependency age는 24.810ms였다. 물리 주기 p50/p95/p99/max는 10.000/10.037/10.406/13.769ms, 물리 active ratio 1.000110이었다.
- plateau03에서는 NX SDK CPU 4/5/6에서 기존 SDK FIFO 1 profile을 사용했다. evidence writer는 SCHED_OTHER, Leaf·owner·watchdog 우선순위는 기존 값이다. 시험 horizon을 49초로 잡아 기존 SpeedPI의 오버슈트와 안정화 및 정차를 포함했다. 4,277개 정상 구간, 541개 정상 정차 구간, 연속 대역 30.320초, 대역 MAE 0.00580m/s였다. 4,900개 정산과 EndAck가 일치했고 기록된 ECU 프로세스가 0으로 종료했다. 당시 NX fixture는 원래 SCHED_OTHER 전용 배치 판정으로 1을 반환해 정식 3회에서 제외했다. 원래 result.json을 보존하고 후속 시험에서는 선언된 SDK 이름·정책·CPU 및 SCHED_OTHER writer를 검사한다.

새 실제 Reference F01 seed 11은 `build/m12-stable/reference-f01/`에 있다. 1,300개 물리/solver/EV 구간, 130개 RGB 쌍 및 216/216 ARM64 replay를 확인했다. 별도 `archive-*.json` 4개는 기존 봉인 주행 7,200구간의 재감사다. 이전 short 빌드와 비교한 native 1,709/1,709, wire 4/4, M4 15/16에서 기존 실패는 `M4AsyncRuntime.TransportTraceCorrelatesOriginalAuthorityWithoutChangingPhysicalResponse`였다. 모델 해시는 `assets.json`, decoder 및 GRU 계약은 native 시험, Git LFS 추적 파일 수는 35다. `wal-regression.json`에서 header/receipt/settled 직후 강제 중단, duplicate, locked writer 및 clean drain 여섯 경계를 확인했다.

plateau04는 보드 fixture와 Host가 모두 0으로 종료한 초기 launcher 기준의 30초 성공 회차다. 정상 4,280, 정차 533, 대역 30.320초, MAE 0.00579m/s, 최대 대역 오차 0.04996m/s였다. tick p99 10.392ms, max 11.873ms이며 정상 stage 여유 하한의 최소는 0.735ms였다. bind부터 원본 export 및 close까지의 비율은 0.310×다. plateau04의 Host에서는 회귀 실행 일부가 겹쳤다. `plateau04-metrics.json`에는 각 프로세스의 CPU/RSS, 3개 SDK high-water, 원래 command와 Actual age 및 온도·전력이 있다.

plateau05에서는 Rear owner slot 18426(NX release 39342276494204ns)에 실행 기록이 없었다. 직전 기록의 요청은 그 직전 slot의 +0.6ms였고 다음 기록은 slot 18427이었다. 39342280494204ns의 독립 watchdog 기한을 12.365µs 지난 시각에 고장을 검출했다. 같은 구간의 monitor 및 다른 ECU는 동작했다. 3,601개 정상 구간 뒤 Host가 보호로 전환했고 총 4,900개의 EV 정산을 마쳤다. 후속 rolling scheduler는 이전 I/O turn이 현재 2ms window 안에서 끝나면 INIT 때 선언한 해당 release에 별도의 실제 body를 실행한다. 이미 지나간 window는 결손으로 남긴다. ring wrap·결손·원본 timestamp 회귀 시험이 이 경계를 검증한다.

guard01에서 기계식 디스크에 WAL까지 둔 경우 Host writer가 정체돼 1,567번째 물리 구간에서 중단됐다. SQLite의 drained=0을 확인했으며 완료로 집계하지 않았다. 이후 `STRATADRIVE_M12_WAL_ROOT`로 새 회차의 WAL을 전용 NVMe 디렉터리에 두고 대용량 원본 export는 별도의 디스크에 보존한다. `trial/native-ev.sqlite` 링크와 WAL 디렉터리가 동일한 DB를 가리킨다. SDK와 actuator 큐 용량은 그대로다.

guard02와 guard03은 수정된 동일 바이너리로 각각 정상 4,279/4,277구간, 정차 535/540구간, 연속 대역 30.320/30.320초, 4,900/4,900 정산, launcher와 NX fixture 0 및 EndAck를 확인했다. guard03에서는 물리 종료·원본 회수 후 실행 중 수정된 shell 파일의 읽기 위치가 바뀌어 후처리가 중단됐다. 보존된 원본에 같은 세 독립 auditor를 다시 실행해 판정을 복원했다. guard02의 실제 선택 여유 min/p1/p5/p50은 1.800/1.904/1.927/3.471ms였다. 전 후보의 같은 값은 −8.713/−6.709/−5.887/−0.546ms다. 각 회차별 전체 분포와 원래 Actual·command age, tick, CPU·RSS·큐·온도·전력·기록량은 `build/m12-stable/guard0*-metrics.json`에 있다. guard와 component 원본은 `build/m12-stable/raw/<회차>`, SQLite는 `/home/alswoghd/stratadrive-38a70e7f/wal/<회차>`에 있다.

격리된 fixture가 생성한 Central, Front, Rear 프로세스를 각각 실제 주행 중 종료했다. Host 검출/네 바퀴 토크 0/1MPa/실제 정지까지 걸린 시간의 보수적 상한(ms)은 Central 5.768/6.077/214.873/625.468, Front 5.716/6.371/215.442/616.070, Rear 4.668/7.933/207.933/618.567이다. 각 주입의 NX 시작·반환 시간과 clock 양끝을 사용했다. 3개 시험 각각 800개 물리·EV 구간과 마지막 100구간의 차체·네 바퀴 정차 유지를 독립 검사했다.

## R4 주행 중 고장 14개 독립 회차

실제 주행 중 각 고장마다 새 actor와 NX 세션을 시작했다. 아래 시간은 주입부터의 보수적 상한(ms)이다. 각 원본의 JSON에는 두 시계의 범위, 실제 선택·제동·정지 시각이 있다.

| 원본 회차 | 검출 | 토크 0 | 1MPa | 정지 | 보호 구간 | 판정 |
|---|---:|---:|---:|---:|---:|---|
| fault-link | 0.046 | 8.636 | 208.634 | 619.331 | 614 | PASS |
| fault-actuation | 15.233 | 15.748 | 218.750 | 629.311 | 613 | PASS |
| fault-actual | 9.385 | 9.987 | 218.993 | 619.586 | 613 | PASS |
| component-central-stop | 5.768 | 6.077 | 214.873 | 625.468 | 612 | PASS |
| component-front-stop | 5.716 | 6.371 | 215.442 | 616.070 | 614 | PASS |
| component-rear-stop | 4.668 | 7.933 | 207.933 | 618.567 | 615 | PASS |
| component-steering-stop | 5.707 | 5.907 | 215.627 | 616.193 | 614 | PASS |
| component-brake-stop | 5.604 | 14.483 | 214.512 | 625.079 | 614 | PASS |
| component-drive-stop | 5.869 | 6.659 | 215.765 | 616.471 | 616 | PASS |
| component-bms-stop | 5.174 | 5.990 | 215.950 | 616.534 | 615 | PASS |
| component-power-stop | 5.681 | 6.285 | 206.296 | 616.891 | 614 | PASS |
| component-service-withdraw | 11.266 | 15.487 | 215.485 | 626.287 | 613 | PASS |
| component-socketcan-crc | 2.433 | 6.169 | 206.168 | 616.808 | 614 | PASS |
| component-socketcan-bus-loss | 11.324 | 15.687 | 215.686 | 626.412 | 612 | PASS |

SocketCAN 두 회차의 초기 clock-only 판정은 FAIL이었다. clock 범위가 실제 검출과 겹쳤다. CRC는 같은 epoch·token·원본 source의 송신→Leaf 수신→거부, bus loss는 격리된 vCAN down 완료를 확인했다. 직전 정상 mask와 Steering 서비스 bit가 떨어진 첫 NX 패킷을 Host 수신 원본과 바이트 단위로 대조했다. CRC 패킷 3310은 NX 거부 뒤 생성돼 Host 검출 666ns 전에 도착했다. bus loss 패킷 3345는 down 반환 뒤 생성돼 검출 952ns 전에 도착했다. 두 회차 모두 최초 주입 가능 시각부터의 최대 지연을 사용했다. 원래 판정과 재감사는 각 원본의 `fault-audit-clock-only.json`, `fault-audit-causal.json`이다.

M12-2B의 기존 독립 보호 원본 host-safety-all/actual/control/central은 네 회차 모두 재감사에 통과했다. 결과는 `build/m12-stable/archive-2b-*.json`이다.

## 엔진 프로세스 종료 및 동일 빌드의 재검증

기존 stable04–06의 launcher는 정상 probe 뒤 자신이 소유한 UE 프로세스에 SIGINT를 보냈고, UE의 반환값 130을 launcher 0으로 변환했다. renew-short01은 정상 476구간 및 정차 242구간, NX 0을 기록했으나 UE의 최종 병렬 GC에서 SIGSEGV가 발생했다. 따라서 옛 launcher의 0은 UE 정상 종료 판정에 사용할 수 없다. 새 서버는 최종 settlement, 잠금 해제, actor 제거 및 동일 session/run을 검사한다. 닫힌 세션에서 game thread가 병렬 GC를 해제하고 자체 엔진 종료를 요청한다. launcher와 독립 auditor는 인증된 응답, 마지막 frame 수, 실제 엔진·probe 0과 signal fallback 유무를 확인한다.

guard04는 기계식 디스크의 bounded wire writer가 포화돼 3,114개 정상 구간 후 보호로 전환했다. 원본 wire와 WAL은 현재 새 회차별 NVMe에 순차 기록한다. guard-short03의 Drive HV dependency는 30.043ms였고 phase-short03은 첫 정상 명령 전 precharge에서 30.090ms였다. Power의 10ms 위상을 실제 INIT enable에 맞추고, 첫 명령을 기다리는 Drive에도 새 물리 wheel이 도착하면 원래 controller body를 실행하도록 했다.

| 회차 | 정상 구간 | 정차 유지 | 속도 대역 | 엔진 / NX | 결과 |
|---|---:|---:|---:|---|---|
| qualified-short01 | 477 | 241 | 660.010ms | 0 / 0 | PASS |
| qualified-short02 | 476 | 241 | 660.006ms | 0 / 0 | PASS |
| qualified-short03 | 477 | 241 | 659.992ms | 0 / 0 | PASS |

세 회차의 UE 모듈은 `8502a5985d0b5af32e1baff8b70e9ffe6412b5a8a20fecb5b073491c8a224634`, Host Plant는 `964f89f157d95c77457934d83e54d2e06044cb9ab5c54e0e6ff1116e18fc5ab4`, NX 어댑터는 `02dd41a3df8f0d23dd346e1f7546b5e2cca74b4f67a362965c031e37a4b117eb`이다. 각 800구간의 320-bin solver와 EV 정산, 9개 프로세스의 전체 2ms release와 4ms watchdog을 감사했다. 예상 밖 보호·만료 적용·skip·queue overflow는 모두 0이다.

qualified-long01은 같은 바이너리에서 265개 정상 구간 뒤 보호로 전환했다. frame 768 취득 뒤 proof 6009의 도착 시점 잔여 여유는 0.052314ms, 다음 proof 6011은 −1.159780ms였다. 최초 제한은 세 명령의 원래 50Hz 부모였다. 보호 선택은 Host 911408982093131ns, 그 뒤 Drive HV dependency는 30.143ms였고 실제 다음 wheel 패킷은 Drive 고장 관측 뒤 0.088ms에 NX에 도착했다. 4,900개 물리·solver·EV는 모두 진행했고 NX 종료는 1이다. 원본은 `build/m12-stable/qualified-long01`에 있다.

## 실제 NX 세션 재가입 및 종료 경계 후속 시험

SimpleVehicle에서 기존 바이너리로 재시작한 `rejoin-physical-baseline-central`은 통과했다. Front/Rear 재시작 회차는 모든 새 epoch ACK 뒤 SourceProtection으로 실패했다. 기존 Drive와 Brake의 감시 원본에는 각각 slot 980과 964의 실제 실행 결손이 있다. 새 Front Steering의 FIFO 17 초기화는 기존 Drive의 slot 시작 0.680ms 전, 새 Rear BMS의 초기화는 기존 Brake의 slot 시작 1.129ms 전에 같은 CPU에서 시작됐다. 기존 monitor job은 양쪽에서 정상 실행됐다. 새 Leaf가 기록용 메모리 및 watchdog을 할당할 때는 SCHED_OTHER를 사용하고, ready 직전에 원래 CPU의 FIFO 17로 전환한다.

수정 바이너리의 `rejoin-setup-central`, `rejoin-setup-front`, `rejoin-setup-rear` 모두 새 실제 NX SimpleVehicle 주행, 정상 정차 및 native oracle을 통과했다. Zone 두 회차에서 생존 PID 유지, 이전 Leaf의 실제 종료, epoch 2의 release mask 255, 이전 명령의 명시적 거부 각 1건을 확인했다. CARLA Host의 application 전환과 단일 Leaf 재가입은 별도 종단 조건이다.

`reader-long01`에서는 headless 관찰자가 Host Plant의 실제 정산 수를 읽었다. 실제 속도 대역 30.320초, MAE 0.005785m/s, 정상 4,277구간·정차 542구간, EV 4,900/4,900, 실제 UE와 NX 종료 0이었다. 전체 bind→close 비율은 0.2944×, tick p50/p95/p99/max는 10.000/10.963/11.344/11.688ms였다. 원본 크기는 1.99GB, NX 입력 전력 평균/최대 8.94/9.35W, CPU 최고 59.66°C였다. CPU·RSS·Actual age·전 후보 분포는 `reader-long01-metrics.json`에 있다.

`reader-short01`은 800개 물리/EV와 Complete 이후 EndAck까지 진행했지만 NX fixture 1을 기록했다. 마지막 sensor가 도착한 뒤 19.600ms 지나 End를 수신했고, 수신 이후에도 Central이 정차 갱신 token 3181을 발행해 만료됐다. Host가 마지막 예상 frame과 WAL durable frame을 직접 맞춘 즉시 End를 보내도록 변경했다. NX Plant는 동일한 frame과 count를 검증하고 EndAck 송신을 마친 뒤 실제 epoch를 공유 메모리에 게시한다. Central은 Complete와 해당 epoch의 종료를 확인한 owner turn에서 운용 발행을 마감한다. 정산 기록 내보내기와 probe의 GET 주기는 이 운용 종료 경계에서 독립적이다.

`term-short01`은 307개 정상 구간 뒤 frame 914에서 보호로 전환했다. 들어온 proof 6706의 수용 여유는 0.926ms였고, 해당 부모로 도착한 다음 구간을 제때 stage하지 못했다. 이후 실험에서는 기존 wall 시험의 UE main thread FIFO 10과 idle wait를 사용했다. 허용된 기존 RT 한도 20, NX MAXN, 실제 expiry와 2ms staging을 유지했다. Host Plant의 FIFO 18이 더 높다. `STRATADRIVE_M12_GAME_PRIORITY=10`으로 이 배치를 지정할 수 있고, 실제 policy와 priority는 각 server-trial.json에 기록된다.

## 최종 8초 반복과 전송 관측

fifo-short02는 정상 정차와 NX 0 이후 UE가 SIGSEGV로 종료됐다. 게임 종료의 호출 경로는 `FPythonScriptPlugin::ShutdownPython → FPyReferenceCollector::PurgeUnrealGeneratedTypes → UEdGraphNode::AddReferencedObjects`였다. headless M12 게임을 시작할 때 사용하지 않는 에디터의 PythonScriptPlugin을 UE 명령행에서 비활성화했다. 외부 CARLA Python RPC, 물리, UE 자체 종료 및 최종 GC는 실제로 실행했다. 이전 스택은 `build/m12-stable/fifo-short02-stack.txt`, 변경 전후 실제 엔진 로그는 각 `runtime/server.log`다.

| 회차 | target 대역 ms | 정상 / 정차 구간 | 실제 선택 여유 min / p1 / p5 / p50 (ms) | UE / NX |
|---|---:|---:|---|---|
| game-short01 | 660.003 | 476 / 243 | 1.105 / 1.109 / 1.119 / 2.119 | 0 / 0 |
| game-short02 | 660.002 | 476 / 243 | 1.090 / 1.122 / 1.196 / 2.013 | 0 / 0 |
| game-short03 | 660.025 | 476 / 244 | 1.075 / 1.153 / 1.164 / 2.038 | 0 / 0 |
| game-delay01 | 649.996 | 477 / 243 | 0.617 / 1.002 / 1.015 / 1.858 | 0 / 0 |

`game-short-campaign.json`은 서로 다른 run UUID와 동일한 engine·probe·Plant·adapter 및 실행 인자를 대조한다. 세 정상 회차의 2,400개 물리 구간과 네 번째 지연 회차의 800구간에서 skip·만료 적용·예상 밖 보호·watchdog 결손·overflow는 0이었다. 표 전체의 Host Plant는 `b6dd9437dcd2f4c8809757821f778c460fe475dbed3b7afc9a9572cc3b00f25c`, NX adapter는 `b08721ad5c34566a1da43e3ad6af742f4f34d982d2404b4511fa5913b74f1697`다. 지연 시험의 정상 Output 7,945개에서 실제 추가 지연은 min/p50/p99/max 0.258/0.570/0.806/1.463ms였다. 해당 회차의 원본 회수 후 launcher 파일 변경으로 마지막 shell 후처리가 중단됐다. 보존된 두 종료 코드와 원본으로 독립 stability 감사를 다시 실행했다.

`game-long01`은 2,579개 정상 구간과 목표 대역 연속 14.400초 후 보호를 선택했다. 최초 거부는 물리 release가 도래하기 전의 ingress였다. proof 44605의 NX observed는 42991205031645ns이고 UE의 실제 ingress 시각은 Host 912751705384632ns이다. 보수적 NX 상한 42991209366025ns까지의 age 4.334380ms가 원래 4ms를 초과했다. 세 Actual 중 Steering·Brake가 새로 도착했고 Steering sequence는 7892→7893이었다. service·credit·release mask는 모두 255였고 clock 재확인은 169ms 전이었다. Host가 거부하기까지 proof가 wire에 도착한 뒤 약 1.13ms가 추가로 들었다. 다음 proof 44606은 거부 후 약 37µs 뒤 도착했다. 전체 4,900개 정산·만료 적용 0·skip 0·active ratio 1.000082×를 기록했고 UE 0, NX 1이었다. 첫 거부 후 shutdown에 진입한 NX의 감시 기록은 이후 Host 보호 구간 전체를 덮지 않는다. 최초 normal 실패 시점과 이 후속 coverage 실패를 모두 보존했다.

`STRATADRIVE_M12_TUNNEL_PRIORITY=8`은 이 시험이 새로 만든 Host SSH forwarding 프로세스에 FIFO 8을 지정한다. 게임 thread 10, Host Plant 18 및 원래 NX 배치를 사용한다. 실제 PID·정책·우선순위는 회차의 `tunnel-schedule.json`에서 확인할 수 있다. 현재 상태와 추가 시험 결과는 아래 최종 판정에서 관리한다.

```bash
python3 deploy/m12_2r/audit_repeats.py build/m12-stable/game-short{01,02,03} --ticks 800 --plateau-ms 500
python3 deploy/m12_2r/audit_stability.py build/m12-stable/game-delay01 --ticks 800 --plateau-ms 500
python3 deploy/m12_2r/endurance_metrics.py build/m12-stable/game-long01
```

## Host 클라이언트 종료와 실제 terminal drain

`forward-long01`에서 Host forwarding FIFO 8을 확인했다. 실제 30.319973초 대역, 4,277개 정상 및 541개 정차, MAE 0.005794m/s, 최대 대역 오차 0.049961m/s, 4,900개 EV/solver, UE·NX 0이다. 최고 속도와 정속 대역 오차는 별개다. 선택 여유 최소 0.075557ms, 전체 후보 min/p1/p5/p50은 −8.252/−6.881/−6.153/−1.396ms였다. 4,899개 tick 간격의 p50/p95/p99/max는 9.999/11.573/11.983/12.465ms, bind부터 원본 내보내기를 포함한 종료까지는 0.3145×였다. 전체 분포 및 CPU·온도·전력은 `forward-long01-metrics.json`에 있다.

`forward-short02`는 정상 476구간, 정차 243구간, Plant·NX·probe 0 이후 UE 종료 −11을 기록했다. Python 플러그인이 비활성인 상태였다. 실제 코어에서 `FEngineLoop::AppPreExit → GLargeThreadPool->Destroy → FSafeRecyclableEvent::Trigger`를 확인했다. 원본 스택은 `forward-short02-core.txt`다. `ansi-short01`은 UE의 진단용 libc allocator로 구별했다. UE는 0으로 종료했으나 NX Plant watchdog, 1개 물리 skip과 보호가 발생했다. 원래 시계·watchdog 기준으로 실패다.

종료할 때 UE가 최종 폐쇄된 세션과 actor 제거를 확인해 종료 준비를 응답한다. launcher가 외부 CARLA probe의 실제 종료 코드 0과 run UUID를 확인하고 게임 thread를 원래 스케줄 정책으로 복귀시킨 다음 동일 UUID의 파일을 게시한다. UE의 game-thread ticker가 이 증거를 읽은 뒤 정상 엔진 종료를 요청한다. 실제 동일 프로세스의 반환값을 계속 검사한다. 이 모듈의 SHA-256은 `667b9dc305985ce8a8224b9711ab6436edb22709afeeeb8422dce51a8e8fce05`다.

`closed-short01/02/03`은 모두 800개 정산, 실제 UE·Plant와 8개 ECU 정상 종료를 기록했다. 처음 두 회차의 fixture는 0, 셋째는 1이었다. 셋째 Central에서 3,175개 발행 중 End 시점 미결 4개 가운데 3개는 응답을 받았고 token 3175는 원래 기한 전 명시적으로 취소했다. 실제 최종 합계는 결과 3,174개와 취소 1개다. 기존 fixture의 `pending_cancelled==0` 검사가 이 회차를 거부했다. 원본 종료 코드는 보존했다. 새 CARLA 판정은 원래 (epoch, token, deadline)별 발행·결과·취소, End의 미결 건수와 Plant의 최종 durable frame을 대조한다. End 이후 추가 발행, 합의 전 취소, 중복, 미결, 만료는 각각 실패한다. 옛 `reader-short01`과 `game-long01`, 기록 삭제·중복·잘못된 token을 주입한 감사 입력이 모두 실패함을 확인했다. 수정 fixture의 새 `drain-short01`은 실제 UE·NX 종료 0으로 끝났다.

## 개별 Leaf 재가입

실제 NX의 독립 프로세스와 격리 vCAN으로 단일 Leaf마다 실행했다. Zone과 나머지 Leaf가 살아 있는 상태에서 죽은 자식의 pidfd 종료를 확인했다. Central 보호 및 물리 보호가 관측된 후 해당 Zone이 별도의 일반 우선순위 worker에서 자식 하나만 다시 시작했다. 교체 완료 상태는 새 epoch의 Prepare가 도착해야 열리고 기존 권한과 보호 latch는 유지한다. 생존 Leaf의 채널은 계속 소비하며 죽은 Leaf로 향하는 기존 work는 원래 token을 기록하고 폐기한다. 두 번째 Leaf까지 잃으면 단일 교체 계약으로 재승인할 수 없다.

최초 `leaf-isolated-steering01`은 새 Steering 프로세스를 생성했으나 epoch 2 Prepare에서 Front 송신 lane 0, method 112가 포화됐다. 실패한 자식과 함께 생존 Brake 채널까지 소비를 중지해 둔 뒤 재개할 때 쌓인 메시지를 동시에 송신했다. lane 용량을 그대로 두고 생존 Leaf 소비를 계속하도록 수정했다. `steering02`의 교차 컴파일 진단 바이너리는 주입 전 Leaf event capacity로 실패했다. 이후 신규 검증은 실제 NX의 기존 C++ 툴체인으로 빌드했다. `steering03`은 이전 Zone 전체 교체용 감사에서 살아 있는 Front를 generation 2로 찾다가 실패했다. `bms04`는 실제 BMS의 송신 전용 CAN 상태 경로에 수신도 요구한 감사에서 실패했다. 최초 결과는 모두 원래 디렉터리에 있다.

최종 `build-leaf-final`의 SHA-256은 `6e3c01856dc802e81d33e2a6702771081258529f844d5cfb8aa84200d05a8a9b`다. 다섯 회차 각각 실제 fixture 0, 교체된 PID와 동일한 생존 7개 PID, epoch 2 mask 255, 이전 세션 명령 거부 1건, 모든 actuator의 정상 명령 갱신, SimpleVehicle 정상 재주행 및 정차를 확인했다.

| 원본 회차 | 교체된 ECU | 새 PID | 생존 PID 수 | native / actuator 갱신 / 물리 |
|---|---|---:|---:|---|
| leaf-isolated-steering06 | Steering | 239628 | 7 | PASS / PASS / PASS |
| leaf-isolated-brake06 | Brake | 239872 | 7 | PASS / PASS / PASS |
| leaf-isolated-drive06 | Drive | 240105 | 7 | PASS / PASS / PASS |
| leaf-isolated-bms06 | BMS | 240393 | 7 | PASS / PASS / PASS |
| leaf-isolated-power06 | Power | 240630 | 7 | PASS / PASS / PASS |

재현 시 NX 프로젝트 디렉터리에서 시험할 Leaf 이름과 새 원본 경로를 지정한다.

```bash
STRATADRIVE_REJOIN_LEAF=steering bash src-leaf-final/deploy/m12_2r/run_ecus.sh \
  build-leaf-final ../m12-2-60eeddcc/deps/install/lib results/NEW_LEAF_RUN restart-live
```

동일 CARLA actor의 종단 재가입에는 별도 증거가 필요하다. 현재 실행된 remote Plant는 binding의 application을 1로 고정하고 NX 수신기는 매 레코드에서 같은 scope를 검사한다. UE의 Host 독립 제동이 설정한 server_trip 역시 같은 application을 다시 열지 않는다. 기존 로컬 42→43 barrier는 Host monotonic과 로컬 보호 proof를 전제로 한다. 위의 5회와 Central/Zone 3회는 이 종단 인수 조건에서 제외했다.
