# M13.1 Classical의 30초 반복 운행

**30초 반복 수용.** 직선과 곡선 각 2회에서 목표 대역, 정상 정차, HV-off와 EndAck를 모두 확인했다.

2026-12-14 KST. [이전 실시간 인계 시험](m13-1-active-handoff.md)과 같은 물리 판정을 적용했다. 기준 커밋은 `984d4d82`다. Host–Orin NX–CARLA에서 독립 Central·Front·Rear·Leaf, SOME/IP·CAN/P05와 Watchdog을 구동했다. 직선과 곡선 모두 0.5m/s가 목표다. 세 명령의 부모가 모두 Classical이고 차체 전방 속도가 0.45~0.55m/s인 실제 연속 시간만 센다. 거리는 Classical 권한을 실제 적용한 구간의 총 이동 거리다.

## 시험 판정

초기 원인 분석 1회, 쓰기 분산만 적용한 2회, 입력 검사까지 함께 적용한 4회를 모두 수록했다. 비교 회차의 보호 시간과 감속 시간은 목표 대역 유지 시간에서 제외했다. [회차별 원본 해시와 수치](m13-1-classical-repeat.json)

| 회차 | 적용 변경 | 경로 | Classical 프레임 | 연속 초 | 거리 m | 물리 간격 최대 ms | 물리 기록 읽기 최대 ms | 판정 |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | --- |
| `s132a` | 계측 | 직선 | 3,180 | 28.70 | 15.564 | 243.53 | 273.95 | 보호 전환 |
| `s132b` | 쓰기 분산 | 직선 | 3,319 | 30.08 | 16.255 | 11.50 | 5.09 | 통과 |
| `c132b` | 쓰기 분산 | 곡선 | 1,701 | 13.91 | 7.998 | 21.85 | 9.83 | 보호 전환 |
| `c132c` | 두 수정 모두 | 곡선 | 3,317 | 30.07 | 16.255 | 11.67 | 6.97 | 통과 |
| `s132c` | 두 수정 모두 | 직선 | 3,318 | 30.08 | 16.254 | 11.90 | 10.08 | 통과 |
| `c132d` | 두 수정 모두 | 곡선 | 3,316 | 30.07 | 16.250 | 15.90 | 13.71 | 통과 |
| `s132d` | 두 수정 모두 | 직선 | 3,318 | 30.09 | 16.261 | 11.70 | 6.17 | 통과 |

물리 기록 읽기 지연은 취득 완료부터 자세 전송에서 사용할 레코드를 읽은 시각까지다. 콜백을 기다리거나 인덱스를 다시 찾은 시간도 포함한다. 쓰기 요청은 별도 프로세스에서 약 250ms 간격으로 제출했다. 최종 네 회차는 경로별로 설정 파일과 경로 입력, 실행 파일 해시가 일치했다. 두 경로의 환경 변수는 경로 선택만 다르다.

| 최종 회차 | 횡오차 p95 m | 방향 오차 p95 ° | 영상 취득→첫 물리 적용 p95 ms | Host 100ms 내 영상쌍 | 정상 정차 초 | 정지 프레임 | EndAck 프레임 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `c132c` | 0.0157 | 0.322 | 139.21 | 541/543 | 1.887 | 105 | 4000 |
| `s132c` | 0.0170 | 0.505 | 139.23 | 540/543 | 1.874 | 105 | 4005 |
| `c132d` | 0.0160 | 0.330 | 139.22 | 542/543 | 1.897 | 105 | 4012 |
| `s132d` | 0.0173 | 0.508 | 139.26 | 540/543 | 1.897 | 104 | 4003 |

최종 네 회차의 물리 프레임 15,208개에서 만료된 정상 명령의 적용과 보호 전환은 모두 0건이었다. 조향·제동·구동 부모, 경로, 정상 정차, HV-off, 최종 정산과 EndAck를 확인했다. 운영 및 엄격 감사, Host와 NX 종료가 모두 통과했다. 제출한 계획 3,954건의 입력 시각을 다시 검사했으며 결정 시 IMU 최대 경과 시간은 14.992ms였다.

영상 2,172쌍 모두 200ms 안에 전달됐다. 이 중 9쌍은 Host의 100ms 처리 목표를 초과했다. 첫 계획과 마지막 계획 사이에 예정 장면이 빠진 경우는 없었고 새 장면 승인 시 직전 원본의 남은 수명은 최소 25.72ms였다. `c132d`의 775번과 776번 자세는 같은 UDP 패킷에 들어갔다. 두 프레임의 원본 기록과 IMU가 모두 남아 있었다.


## 실패 시각 대조

### Host의 물리 기록과 자세 전송

기존 곡선 `c131f`의 3653번 RGB는 UE 캡처 요청부터 렌더 작업 시작까지 45.10ms가 걸렸다. 직선 `s131j`의 3371번 Depth는 복사 제출부터 GPU 준비 관측까지 196.80ms가 걸렸다. 두 구간은 추론을 시작하기 전이다. 이전 자료만으로 IMU 콜백과 물리 기록 대기 시간을 분리할 수 없어 Host에 원본 프레임과 단조 시각을 추가 기록했다.

`s132a`에서 유사한 지연을 재현했다. 3633번의 물리 취득 완료를 기준으로 IMU 콜백은 0.498ms 뒤에 시작했다. 3633~3636번의 IMU는 모두 도착했지만, 자세 전송 작업이 네 물리 기록을 처음 함께 사용한 시각은 3633번 취득 완료 후 273.945ms였다. 그 사이 Central의 마지막 요청은 3632번 자세를 사용했고, 후속 네 슬롯에서 `PoseAge` 거부가 기록됐다. 3636번 이후 UE의 프레임 시작부터 CARLA 사전 틱까지 241.554ms, 물리 적용 사이에는 243.535ms의 공백이 있었다. 첫 Host 보호 선택에서 실제 0Nm·1MPa 도달까지 223.309ms였다. 이 측정은 통신 단절 주입 시험과 별개다.

당시 Host NVMe의 약 1초 표본에서 쓰기 속도가 168.65MiB/s까지 올라갔다. 커널의 지연 쓰기 만료 설정은 30초였다. 자세 전송은 실시간 물리 파일의 인덱스와 원본을 읽기 때문에 IMU만 먼저 도착해도 결합을 완료할 수 없다. 이 기록은 지연 순서를 보여 준다. 기존 회차의 모든 UE 대기가 같은 디스크 작업에서 발생했다고 단정할 수는 없다.

### Orin NX의 계획 결정 시한

기록 쓰기만 분산한 직선 `s132b`는 정상 종료했다. 곡선 `c132b`에서는 13.91초 후 다른 경계에서 보호로 전환했다. 2168번 자세를 사용한 시각은 NX 기준 818155631527373ns, IMU 원천은 818155617699706ns였다. 남은 6.172ms는 기존 6ms 예비 검사에 충분했으나 결정까지 6.663ms가 걸렸다. 결정 시점의 IMU 경과 시간은 20.491ms로 수명 20ms를 넘었다. 531번 후보는 제어 권한을 얻지 못했고, 다음 시도는 530번이 의존한 장면의 원래 만료 뒤였다.

## 수정 범위

- Host의 별도 프로세스가 250ms마다 물리·solver·ingress·정산·wire 파일에서 새로 채워진 페이지에만 Linux `sync_file_range` 쓰기를 요청한다. 파일은 읽기 전용으로 열고 마지막 부분 페이지는 소유자에게 맡긴다. 완료 여부와 영속성은 기존 생산자의 종료 동기화 및 원본 감사로 확인한다. 전역 커널 설정과 EV 원장의 커밋 정책은 유지했다. `writeback.csv`는 요청한 범위와 호출 시간을 담는다.
- NX Classical은 새 시도를 시작하기 전에 원래 자세 원천과 가용력이 결정 상한 10ms까지 유효한지 확인한다. 장면은 가장 늦은 결정 뒤에도 한 슬롯 이상 유효해야 한다. 입력이 부족하면 다음 관측에서 다시 결합하며 30ms 최소 시도 간격을 소모하지 않는다. 명시적 무효 입력은 네이티브 Supervisor에 전달한다. 실제 결정 시의 유효성 검사, Controller 위상, PI 갱신, 10ms 전체 물리 적용 조건과 독립 보호는 유지했다.
- `pose-timing.csv`는 IMU·GNSS 콜백 진입과 등록, 물리 취득 완료와 전송용 읽기, 새 프레임을 포함한 UDP 제출 시각을 기록한다. 여러 프레임을 묶은 전송은 최신 프레임에 한 번 집계한다. 수신 여부는 NX 기록과 별도로 대조한다. `live-plan.jsonl`에는 NX 단조 시계로 환산한 세 원천 시각을 추가했다.

## 회귀 및 자원

Host CTest 1,719건, Python 76건과 NX `WallActivePlan` 5건이 통과했다. 기존 NX 운영 승인 시험은 35/38이었다. `CoupledFiveMsPlantProgressWithoutRelaxingNativeBudgets`의 30ms 및 정상 적용 수 검사, `StructuredPreviewKeepsOriginalIntervalAndExpiry`와 `RecoveryPreviewKeepsOriginalGateAfterStaging`의 대기 절감 수 검사가 계속 실패했다. 기존 판정과 시간 제한을 유지했다.

최종 4회차의 NX 표본 152개에서 RAM 3,885~3,946MB, CPU 55.8~61.2°C, GPU 53.7~60.0°C, 입력 전력 8.2~14.0W를 관측했다. 회차별 NX 임시 원본 최대 점유는 74.84MiB였다. Host 원본을 대조한 뒤 중복 실행본과 NX 임시 기록을 회수했다. Host E는 1.8TiB, NVMe는 24GiB, Orin NX는 71GiB가 남았다. 각 회차 종료 후 CARLA 모듈 세 개와 NX의 CPU·GPU 최소 클록을 원래 값으로 복원했다.

## 판정 한계

네 회차 모두 매회 543쌍 중 최초 15쌍은 초기 정지 중에 `MetricReason::CapturePose`로 거부됐고 이후 528쌍은 승인됐다. 직선 두 회차의 UE 로그에는 이전 직선 `s131h`와 동일하게 Vulkan의 `Invalid texture in SRT table` 경고가 각 6,780건 남았다. RGB·Depth 쌍의 프레임 순서, 원본 해시와 계획 공급을 확인했다. 렌더링 품질에 대한 경고의 영향은 따로 판정하지 않았다.

이번 수용 범위는 해당 구성의 30초 저속 실시간 Classical 반복이다. Learned 4302의 5분 결과는 [기능 SIL](m13-active-continuity.md#4302-기능-및-실시간-sil)에서 측정했다. 5·15·30분 실시간 Active, 이동 중 Learned→Classical 전환, 고속 운행은 이번 결과에 포함되지 않는다.

## 재현

[운영 런타임과 기동 순서](m13-operating-runtime.md), [기존 Active 실행 인자](m13-1-active-handoff.md#회귀와-재현)를 사용한다. 기존 ARM64 SDK 환경에서 새 운영 소스를 준비하고 같은 소스를 NX의 실행 위치에 동기화한다. 수신기는 예열한 FP32 CUDA Graph를 쓴다. 카메라는 960×576 RGB·Depth, `period_frames=7`, GNSS는 20Hz다. 4,312틱은 종료 상한이고 정지 유지와 EndAck가 완료되면 종료한다.

```bash
bash deploy/m12_2r/profiles/prepare_operating.sh "$NEW_SOURCE"
export STRATADRIVE_M13_WALL_ACTIVE=classical STRATADRIVE_M12_LIVE_PLANNER=1
export STRATADRIVE_M12_CONTROLLER_HZ=100 STRATADRIVE_M12_CONTROLLER_INPUT_WAIT=0
export STRATADRIVE_M13_WALL_GNSS_HZ=20 STRATADRIVE_M12_STATIONARY_INIT_MS=2500
export STRATADRIVE_PLATEAU_MS=30000 STRATADRIVE_WALL_TICKS=4312
export STRATADRIVE_M13_PACED_WRITEBACK=1 STRATADRIVE_M13_POSE_TIMING=1

# 실행을 마친 각 회차에서 실제 종료·권한·경로·시각을 다시 대조한다.
python3 deploy/m12_2r/audit_operating_end.py "$RUN" 4312
python3 deploy/m12_2r/audit_active_plan.py "$RUN" --plateau-ms 30000
python3 deploy/m12_2r/audit_route.py "$RUN" "tests/integration/carla/scenarios/m8_${ROUTE}30_v1.json" 0.5
python3 deploy/m12_2r/audit_pose_timing.py "$RUN/trial"
```

`RUN`은 회차 디렉터리, `ROUTE`는 `straight` 또는 `curve`다. 운영 프로필의 Classical Active는 기본적으로 분산 쓰기를 켠다. 비교용으로 `STRATADRIVE_M13_PACED_WRITEBACK=0`을 지정할 수 있다. 자세 시각 기록은 선택 사항이다. `s132a`만 추가로 UE StatePath와 InterFrame 계측을 사용했다. NVMe 속도는 실제 물리 적용 구간 안에 완전히 들어온 약 1초 길이의 파티션 표본에서 구했다. 다른 프로세스가 쓴 데이터도 포함한다.

회차 7개의 원본과 실행기는 Host `/e/stratadrive-m131a.rj2OrZ`에 보관했다. `src1`은 계측, `src2`는 쓰기 분산, `src3`는 두 수정을 적용한 실행 소스다. 최종 네 회차는 `src3`를 사용했다. `src4`에는 입력 시각을 대조하는 사후 감사만 추가했다. 이 감사로 4회차의 권한·종료·경로를 다시 검사했고 기존 권한·경로 보고서와 바이트 단위로 일치했다. `archive`에는 물리 파일과 EV 원장의 SHA-256 목록이 있다. [수치 원본 목록](m13-1-classical-repeat.json)의 `final_route_inputs_sha256`은 경로별 실행 입력과 모듈 해시를 담는다.
