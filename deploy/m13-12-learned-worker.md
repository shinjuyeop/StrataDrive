# M13.12 실시간 Learned 작업자의 CPU 시간과 물리 전환

2026-12-15. [M13.11](m13-11-learned-timing.md)의 `f1b47a15`에서 시작했다. [실측 JSON](m13-12-learned-worker.json)에 회차별 물리 적용, 시간 분포, 전환별 원래 요청, 실행 설정과 SHA-256을 기록했다.

**계획 스레드를 CPU 2에 유지하고 추론만 CPU 7에 배치한 일반 주행에서 이동 중 Classical 전환이 16회에서 7회로 줄었다.** 4302의 실제 적용률은 86.79%에서 93.98%로 올랐다. 차량 전체는 목표 대역을 12.28초 유지했고 4302 단독 최장은 4.30초였다. 12초 수용 기준은 충족하지 못했다.

## 측정 방법

Host의 CARLA Town04_Opt와 Orin NX에서 물리 10ms, Controller 100Hz, GNSS 20Hz, 960×576 RGB·Depth 70ms, CUDA Graph, 목표 0.5m/s를 유지했다. 4302 FP32 모델과 단일 스레드 ONNX Runtime 실행 설정은 그대로다. 일반 주행은 각 배치를 한 번씩 측정했다. 주행 시간과 입력 시점이 달라서 배치 변경의 효과가 항상 같다고 볼 수 없다.

- 네이티브 계획이 큐에 넣은 시각, 작업자가 계산을 시작한 시각과 반환 시각을 NX 단조 시계로 기록했다. 제출부터 시작까지를 큐 대기, 시작부터 반환까지를 경과시간으로 썼다. 기존 `inference_wall_ns`보다 넓은 구간이며 입력 검사도 포함한다.
- Linux의 `CLOCK_THREAD_CPUTIME_ID`와 `getrusage(RUSAGE_THREAD)`로 작업자 CPU 사용시간과 자발적·비자발적 문맥 전환 횟수의 차이를 구했다. 경과시간에서 CPU 시간을 뺀 값에는 실행 대기, 중단, 블로킹과 두 계측 경계의 차이가 포함된다. 특정 스레드가 지연을 유발했다고 단정할 수 없다.
- 제어에 전달하는 원본 참조를 먼저 보낸다. 뒤늦게 회수한 완료 기록은 원래 Learned 일련번호에 붙이고, 전환은 해당 슬롯이 제안한 Classical 번호와 실제 조향·제동·구동 세 역할의 적용 기록을 대조한다. 서로 다른 두 번호를 혼용하지 않는다. 폐기된 결과로 승인을 바꾸지 않는다.
- 물리 전환은 0.05m/s 초과, 세 역할 일치, 25ms 이내의 연속 프레임에서 4302 다음에 처음 적용된 Classical 계획으로 센다. 복귀도 같은 조건으로 확인한다. 첫 계획이 복귀 심사 중이거나 이력 준비 중일 수 있다. 이 경우 최초 원인이 된 시간 초과와 같은 사건으로 간주하지 않는다.
- 10ms 결정 기한과 원 입력의 만료, 1ms 여유, 직전 제안 만료 전 20ms 인계 여유를 유지했다. 승인·복귀·정차·보호 조건과 제어 태스크 우선순위는 변경하지 않았다. [시간 계약](../docs/requirements/timing-requirements.md) · [ADR-0151](../docs/archive/design-decisions.md#adr-0151)

## CPU 시간과 남은 시간

`m1312a`의 실제 전환 16건은 모두 IMU가 대기를 먼저 제한했다. 시작부터 한도까지 남은 시간 중앙값은 5.391ms, CPU 시간은 2.647ms, 경과시간은 8.413ms였다. **16건 중 14건은 CPU 시간만 보면 남은 시간 안에 들어왔다.** 나머지 2건은 CPU 시간도 남은 시간보다 길었다. 16건 모두 비자발적 문맥 전환이 있었고 자발적 전환은 없었다. 이는 각 작업의 시간 비교이며 중앙값끼리 뺀 값으로 분류하지 않았다.

| 일반 회차 | 배치 | 제출 / 한도 내 완료 | 제출 → 시작 p95 | CPU p95 | 경과 p95 | 경과 − CPU p95 |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| m1312a | 계획·추론 CPU 2 | 959 / 925 | 0.141ms | 2.947ms | 4.786ms | 2.112ms |
| m1312b | 추론 CPU 3 | 981 / 948 | 0.230ms | 2.895ms | 5.223ms | 2.531ms |
| m1312c | 추론 CPU 7 | 859 / 841 | 0.146ms | 2.889ms | 4.632ms | 2.121ms |
| m1312d | 추론 CPU 7, 영상 수신·복원은 0~6 | 931 / 905 | 0.142ms | 2.985ms | 4.249ms | 1.343ms |

CPU 3 배치에서는 작업을 제출하지 못한 시간 초과 10건에서 이전 계산이 다음 슬롯의 제출 절차가 끝난 뒤까지 이어졌다. 그중 5건이 실제 전환의 첫 계획과 연결됐다. CPU 7 배치의 7회 전환은 IMU 한도 3회, 한도 전 미제출 1회, 복귀 심사 3회였다. IMU 한도 3건 중 1건은 제출까지 7.612ms가 소요돼 작업 시작 시 남은 시간이 0.914ms였다. 1건은 남은 시간 3.558ms에 대해 3.575ms가 걸렸고, 1건은 5.398ms에 대해 7.225ms가 걸렸다.

### 영상 수신·복원 분리 실험

NX의 영상 수신 시작부터 RGB·Depth 양쪽 복원이 끝나기 전까지 시작한 작업만 묶었다. 오래 걸린 작업이 다음 영상과 우연히 겹치는 경우를 줄이기 위해 시작 시각으로 구분했다.

- `m1312c`에서는 이 구간에 시작한 167건의 경과시간과 CPU 시간 차이가 p95 3.207ms였다. 그 밖의 692건은 1.478ms였다.
- `m1312d`에서는 네이티브 계획과 Metric을 시작한 후 영상 수신 스레드와 이후 생성되는 복원 작업자만 CPU 0~6으로 제한했다. 해당 차이는 각각 212건에서 1.311ms, 719건에서 1.412ms였다.
- 이때 인계 한도가 지난 제출 생략이 실제 전환으로 이어진 경우가 7회였다. 총 전환은 18회, 적용률은 82.09%로 악화했다. 이 변경은 제외했다. 최종 일반과 주입은 CPU 7을 추론에 지정하고 수신 스레드의 기존 CPU 범위를 유지했다.

## 실제 주행과 복귀

Active 구동이 확인된 프레임에서 Learned와 Classical 비중을 계산했다. 차량 전체와 4302 단독은 같은 0.45~0.55m/s 대역에서 따로 판정한다. `m1312e`에만 이동 중 시간 초과를 주입했다.

| 회차 | Learned / Classical | 적용률 | 이동 중 전환 / 복귀 | 차량 목표 유지 | 4302 단독 최장 | 물리 RTF |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| m1311e 이전 일반 | 1,979 / 259 | 88.43% | 14 / 14 | 12.270초 | 3.180초 | 0.999722 |
| m1312a 계측 기준 | 1,977 / 301 | 86.79% | 16 / 16 | 12.290초 | 3.040초 | 0.999691 |
| m1312b CPU 3 | 1,847 / 354 | 83.92% | 19 / 18 | 12.270초 | 2.040초 | 0.999715 |
| m1312c CPU 7 | 2,059 / 132 | **93.98%** | 7 / 7 | 12.280초 | 4.300초 | 0.999672 |
| m1312d 영상 수신·복원 분리 | 1,696 / 370 | 82.09% | 18 / 18 | 12.280초 | 2.900초 | 0.999703 |
| m1312e CPU 7 주입 | 2,025 / 137 | 93.66% | 7 / 6 | 12.280초 | **7.350초** | 0.999718 |

주입 슬롯에서 1.189ms 뒤 네이티브 결정을 내렸고 2.755ms 뒤 전송을 마쳤다. Central에서 3.262ms 뒤 Classical 649번을 선택했다. **물리 983번에서 8.207~8.716ms 뒤 세 역할에 Classical을 적용했고 1019번에서 360.015ms 뒤 4302로 복귀했다.** 첫 적용 시 실제 속도는 0.197m/s였다. 주입 조건은 계획 입력의 추정 속도 0.2m/s 초과다. 주입 뒤의 복귀는 원본 감사에서 통과했다.

`m1312e`의 나머지 전환 6회는 IMU가 대기 시간을 제한했다. 마지막 전환에서 2628~2631번 4프레임 동안 계속 Classical을 적용한 후 정상 정차 절차로 넘어갔다. `m1312b`도 마지막 2652~2663번 12프레임이 Classical이었다. 이 두 전환은 이동 중 복귀를 확인하지 못했다.

다섯 회차에서 차량·경로·정상 정차·종료가 운영 및 엄격 기준을 통과했다. 보호 프레임, 만료 명령 적용, 세 역할의 부모 요청 불일치, 독립 감시 오류는 모두 0건이었다. 다섯 회차 모두 4302 단독 12초 판정에서 실패해 전체 실행기 종료 코드는 1이다. CARLA와 NX 실행 프로세스는 모두 0으로 종료했다.

## 영상 공급과 물리 제어

| 지표 | m1312a 기준 | m1312c 일반 | m1312e 주입 |
| --- | ---: | ---: | ---: |
| 영상 추론 p95 | 40.763ms | 40.436ms | 41.285ms |
| 네이티브 Metric 계산 p95 | 5.470ms | 5.221ms | 5.738ms |
| 취득 → NX Metric 승인 p95 | 94.774ms | 93.470ms | 95.413ms |
| 승인 → 첫 결정 p95 | 14.469ms | 14.512ms | 14.442ms |
| 결정 → 첫 요청 p95 | 9.008ms | 9.548ms | 8.648ms |
| 취득 → 첫 물리 적용 p95 | 159.071ms | 159.014ms | 159.006ms |
| 영상 100ms 이내 / 200ms 이내 / 전체 | 394 / 395 / 395 | 380 / 382 / 382 | 376 / 378 / 378 |
| Host 100ms 기준 미충족 구간 최대 | 30.451ms | 30.456ms | 35.477ms |
| NX 제안에 사용한 장면 사이 공백 최대 | 0ms | 0ms | 0ms |
| Active 시간 / 거리 | 22.770초 / 8.393m | 21.900초 / 8.527m | 21.610초 / 8.233m |
| 배정된 Central 요청 / 전체 | 2,212 / 2,212 | 2,132 / 2,132 | 2,101 / 2,101 |
| 물리 간격 p95 / 최대 | 10.029 / 11.771ms | 10.039 / 12.307ms | 10.054 / 12.411ms |
| Host UE4 RSS 최대 | 4.329GiB | 4.264GiB | 4.226GiB |
| Orin RAM / 접합 온도 / 전력 최대 | 3,951MB / 59.656°C / 14.164W | 3,959MB / 59.906°C / 14.205W | 3,978MB / 59.937°C / 14.164W |
| WAL 최대 점유 / 용량 | 10 / 256 | 12 / 256 | 10 / 256 |

단계별 p95의 모집단은 다르다. 전체 지연은 영상별로 연결한 최초 물리 적용을 기준으로 계산했다. Host의 100ms 기준 공백은 영상 소비 시각으로 계산하며 NX의 장면 공백은 계획에서 사용한 장면의 승인과 원래 만료를 대조한다. 짧은 회차에서 4302 적용이 늘었지만 취득부터 물리 적용까지의 p95는 약 159ms에 머물렀다.

## 회귀와 남은 범위

Host CTest 1,736/1,736, Python 174/174, ARM64 Metric 13/13, 계획·인계 29/29가 통과했다. ARM64 운영 진입은 36/39다. 다음 세 실패는 이전과 같다.

- `M7WallAdmission.CoupledFiveMsPlantProgressWithoutRelaxingNativeBudgets`
- `M7WallAdmission.StructuredPreviewKeepsOriginalIntervalAndExpiry`
- `M7WallAdmission.RecoveryPreviewKeepsOriginalGateAfterStaging`

이번 단계에서는 모델을 재학습하지 않았다. [4302 학습과 독립 평가](m13-active-continuity.md), [기능 SIL과 기존 실시간 범위](m13-10-learned-dispatch.md#m13의-검증-범위)를 유지한다. 기능 SIL 5분의 4302 적용은 14,857/14,862프레임이고 선행차 간격 p95 5.300m는 목표 5m를 넘었다. 실시간 Classical은 [M13.7에서 재출발 후 300.090초](m13-7-concurrent-planning.md)를 확인했다. [명령 인계 변경 후 30.070초](m13-8-active-handover.md)에서 역할별 부모 요청 불일치가 0/3,008프레임이었다. 변경 후 Classical 5분 재검증과 15·30분 확대는 남아 있다.

4302 단독 실시간 12초 기준에 미달해 30초·5분·15분·30분은 진행하지 않았다. 이번 주입은 추론 시간 초과에 한정했다. 공통 입력 상실 시 100ms 감지·230ms 물리 보호 응답과 960 영상의 정지 차량·보행자 대응은 실시간 검증이 남았다. M14 속도 확대는 시작하지 않았다.

## 재현

구현은 `36e4d8ca`다. [운영 빌드 절차](m13-2-active-mission.md#재현)와 [프로필 생성기](m12_2r/profiles/prepare_operating.sh)를 사용한다. 이전과 같이 Host E에 실행 스크립트, 회차별 환경, 원본과 실행 스냅샷을 보관했다. `src1`은 계측 기준, `src2`는 작업자 분리, `src3`은 제외한 영상 수신·복원 분리, `src4`는 주입 실행본이다. Python 캐시를 제외하고 `src2`, `src4`, 구현 커밋에서 재생성한 운영 소스가 일치했다.

양단 `STRATADRIVE_M13_WALL_ACTIVE=learned`, `STRATADRIVE_M13_POSE_TIMING=1`, `STRATADRIVE_M13_MISSION=0`, Host `STRATADRIVE_WALL_TICKS=2950`, `STRATADRIVE_PLATEAU_MS=12000`을 설정한다. NX에서 `STRATADRIVE_M13_LEARNED_CPU=2`를 지정한다. `STRATADRIVE_M13_WORKER_CPU`는 기준 회차에서 생략하고 분리 시 3 또는 7을 지정한다. 주입 시험에서만 `STRATADRIVE_M13_MOVING_TIMEOUT=1`을 추가한다.

```bash
ROOT=/e/stratadrive-m1312.94QLfa
for run in m1312a m1312b m1312c m1312d m1312e; do
    python3 deploy/m12_2r/audit_learned_worker.py "$ROOT/$run"
    python3 deploy/m12_2r/replay_learned_handover.py "$ROOT/$run" --pose-timing --controller --physical
    python3 deploy/m12_2r/audit_active_plan.py "$ROOT/$run" --transition-details
    python3 deploy/m12_2r/audit_active_dispatch.py "$ROOT/$run" --physical
    python3 deploy/m12_2r/audit_stop_transition.py "$ROOT/$run" --require-echo
    python3 deploy/m12_2r/audit_operating_end.py "$ROOT/$run" 2950
done
python3 deploy/m12_2r/audit_active_plan.py "$ROOT/m1312e" --require-moving-timeout
PYTHONPATH=deploy:tests/integration/carla:. python3 -m unittest discover -s deploy/m12_2r
ctest --test-dir build/m12-2-host/native --output-on-failure
```

단독 유지 판정은 `python3 deploy/m12_2r/audit_active_plan.py "$ROOT/m1312c" --plateau-ms 12000`으로 재현한다. `plateau_verified=false`와 종료 코드 1을 확인했다.

다섯 회차의 Host 보관본을 전송 후 두 번 대조하고 스풀과 WAL의 체크섬을 확인한 뒤 임시 사본을 회수했다. Orin 결과 폴더는 비어 있다. Host CPU 상한 100%, NX CPU 및 GPU 최저 클록 729600kHz와 306000000Hz, Host 엔진 설정이 복원됐다. 잔여 공간은 Host D 24GiB, E 1,631GiB, NVMe 27GiB, Orin NX 71GiB다.
