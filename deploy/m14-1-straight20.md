# Town06 직선에서 20km/h로 주행한 뒤 정상 정차하기

2026-12-16 · M14-1 Host 기능 SIL · [실측값과 해시](m14-1-straight20.json) · [시험 조건](../docs/test-plan/m14-speed-protocol.md) · [ADR-0170](../docs/archive/design-decisions.md#adr-0170)

**시드 11과 29 모두 정속 유지, 정상 정차와 고전압 차단을 통과했다.** Town06_Opt 40번 도로 −7차선의 고정 경로 S01에서 단독 차량이 진행했다. CARLA의 RGB·Depth, GNSS, IMU와 바퀴 속도로 주행을 계획했다. 차체의 실제 위치와 방향은 평가에만 사용했다.

![Town06의 설계 입력과 실제 속도. 가속 시작 후 18.34초부터 10초간 최대 오차를 측정하고 28.34초에 정상 정차를 요청했다.](../docs/media/carla/straight20.svg)

[그래프 읽기](../docs/media/carla/README.md#20kmh-직선-주행) · [실행 방법](#재현)

## 속도와 정차

시드 11에서 구동력 제한을 반영한 가속 상한은 약 0.331m/s²였다. 설계 입력 0.417m/s²보다 낮아 가속 중 차이가 최대 4.30km/h까지 벌어졌다. 16.20초에 실제 속도가 19km/h에 도달했다. 정속 평가는 사전에 정한 18.34~28.34초를 그대로 사용했다.

| 측정 항목 | 시드 11 | 시드 29 |
| --- | ---: | ---: |
| 정속 최대 오차 | 0.046km/h | 0.046km/h |
| 횡오차 p95 | 0.053m | 0.018m |
| 방향 오차 p95 | 0.470° | 0.182° |
| 최대 초과율 (설계 입력 / 제한 후 목표) | 0.000% / 0.112% | 0.000% / 0.129% |
| 정차 요청 시 차속 | 19.977km/h | 19.975km/h |
| 실제 제동압 응답 | 68.0ms | 68.0ms |
| 정차 요청 후 정지 / 전원 차단 | 5.768초 / 6.558초 | 5.768초 / 6.558초 |
| 정차 요청 직후부터 정지까지 이동 | 16.14m | 16.13m |
| 검증한 RGB·Depth 쌍 / GNSS 원본 | 450 / 900 | 450 / 900 |
| 재생 일치 계획 / 추가 지면 표본 | 686 / 15,824 | 686 / 15,824 |
| 정산 완료 / 보호 적용 구간 | 4,500 / 0 | 4,500 / 0 |

시드 11은 `m141c`, 시드 29는 `m141d`다. 두 회차 모두 위치 추정 준비 후 정속 평가 표본 200개를 확보했다. 각 회차에서 실제 20Hz GNSS 원본 900개를 확인했고 이상치 거부는 없었다. 측정 주기를 바꾸면 같은 시드에서도 잡음이 발생하는 시각이 달라진다. 이 결과만으로 같은 이상치가 들어와도 제동이 계속된다고 판단할 수는 없다.

브레이크 응답은 정차 요청부터 해당 요청에 따른 실제 제동압이 45kPa에 도달할 때까지의 시간이다. 정지 시점은 네 바퀴의 회전이 모두 0이고 차체 전방 속도의 절댓값이 0.001m/s 이내인 첫 물리 표본이다. 이동 거리는 요청 직후 첫 표본부터 그때까지 후륜 축 중심의 경로 진행량이다. 첫 표본은 요청보다 약 8ms 늦어 그 사이의 이동은 포함하지 않는다.

## 보호 전환이 발생한 두 회차

| 회차 | 확인한 원인 | 조치 |
| --- | --- | --- |
| `m141a` · 시드 11, 기본 통로, GNSS 10Hz | 물리 인덱스 3,016에서 정지 예상 위치의 차체 외곽에 필요한 반폭은 1.268m였다. 확인된 1.25m를 벗어나 정차 요청 약 0.39초 전에 계획이 거절됐다. 정속 최대 오차도 1.454km/h로 기준을 넘었다. | [기존 평탄로 관측](../docs/interfaces/metric-world-model.md)을 적용했다. 좌우 1.39m에서 한 열씩 추가로 확인하고 기본 열과 양쪽 가장자리가 지지된 셀만 반폭 1.45m까지 사용한다. |
| `m141b` · 시드 11, 추가 지면 관측, GNSS 10Hz | 정속 최대 오차 0.046km/h로 정시 제동을 시작했다. GNSS 3,289번 프레임의 이상치 점수 12.12가 한계 9.21을 넘어 거부됐다. 약 1.92초간 제동한 뒤 유효 측정의 나이가 160ms가 되어 보호로 전환했다. 전원 차단은 완료되지 않았다. | [20Hz 실제 센서 취득](../docs/archive/design-decisions.md#adr-0135)을 사용했다. 이상치 한계와 위치 수명 150ms는 유지했다. |

두 회차 모두 4,500개 물리 구간에서 바퀴가 한 일과 배터리 에너지 정산을 대조했다. 첫 개발 빌드에는 정차 설정 출력이 없어 진단 자료로만 보존했다. 두 회차 모두 정상 주행 수용에서 제외했다.

## 실행 범위와 한계

- [전용 프로필](../profiles/m14-straight20-v1.json)과 [Classical 검증 경로](../docs/interfaces/classical-planner.md#s01-직선의-속도-설정)를 사용했다. 기본 속도 상한은 2m/s로 유지했다. 승인 계획의 최초 시각과 만료를 유지하고 정차 인계 후 세 역할의 응답, 실제 바퀴와 배터리 상태를 대조했다.
- 원래 계획 입력을 네이티브 실행 파일로 두 번 재생해 온라인 기록과 비교했다. 시드 11에서 계획이 참조한 영상의 최대 나이는 92.01ms 이내, 제어기가 참조한 계획의 최대 나이는 40ms였다. 일반 명령이 물리 구간 종료를 덮은 최소 여유는 1ns였다. 이는 만료 시각을 제외하는 시뮬레이션 계약의 결과이며 실시간 지연을 감당할 여유로 해석할 수 없다.
- 사용된 Depth 원본의 해시와 추가 지면 표본을 다시 확인했다. [물리 검증](../tests/integration/carla/audit_m7_1r_work.py)은 세 역할의 원본 명령과 Actual, 바퀴별 일, 배터리 에너지 정산을 확인한다.
- 45초는 시뮬레이션 시간이다. 시드 11에서 영상의 상태 기록부터 쌍 처리 완료까지 벽시계 p95가 약 426ms였다. 이 결과는 분산 실시간 주행이나 Host–NX 종료 확인을 입증하지 않는다.
- 예약 정차에서 측정한 응답과 이동 거리에는 위험물 최초 가시화부터 인식·판단까지의 시간이 없다. 장애물 정지거리나 [노선 예산](m14-0-route-study.md)의 전체 지연으로 사용하지 않는다. [정지 차량 시험](m14-1-stopped-car.md)에서 관측부터 제동까지의 시간을 별도로 측정한다. 곡선, Learned 제어, 보행자와 입력 상실은 이 단독 주행의 범위 밖이다.

## 회귀 확인

기존 M11의 직선, 평탄 곡선과 정지 차량 시험을 다시 평가했다. 시드 11의 `f01-11`, `f02-wide-11`, `f03-car-final-11`에서 결과 JSON이 보관본과 바이트 단위로 일치했다. [M14-0 노선 계산](m14-0-route-study.md#재현)과 기존 30km/h 정차 6,000구간의 재검증 결과도 일치했다.

M14 Python 테스트 17개가 통과했다. CARLA 실행 중 병행한 Host CTest에서는 `M4GuardWall`의 `monitor`와 `physical` 두 건이 실패했다. CARLA 및 원본 평가가 종료된 뒤 같은 빌드와 병렬도에서 전체 1,815개가 통과했다. 시간 기준은 변경하지 않았다. 병행 실행의 실패 원인은 확정하지 못했다.

## 재현

[Host 빌드](README.md#빌드-선택)와 [CARLA 준비](../docs/carla-guide.md)를 마친 저장소 루트에서 실행한다. `SD_TOOLS`는 `UnrealEngine_4.26`과 `m7-source`를 포함하는 도구 디렉터리, `SD_RESULTS`는 외부 결과 디렉터리다. 기존 M10 CUDA 환경과 D-FINE M960 모델을 사용하며 평가용 Python에는 NumPy가 필요하다. CARLA RPC 2200번 포트를 한 회차만 사용하도록 한다. 표본·원시 영상과 검증 결과에 회차당 약 4.2GiB가 필요하다.

```bash
set -eu
i=tests/integration/carla
bin=build/host-test/$i
cmake --preset host-test
cmake --build build/host-test --parallel 5
cmake --build build/host-test --target m14_route_probe --parallel 5
python3 "$i/test_m14_route_study.py" -v
python3 "$i/test_m14_straight20.py" -v
ctest --test-dir build/host-test --output-on-failure -j 3

export VK_ICD_FILENAMES=/usr/share/vulkan/icd.d/nvidia_icd.json
export PYTHONPATH="$PWD:$PWD/tests/integration/perception"
for seed in 11 29
do
  run=$(mktemp -d "$SD_RESULTS/s01-20-$seed.XXXXXX")
  python3 "$i/m7_1o_run.py" \
    --engine "$SD_TOOLS/UnrealEngine_4.26" --source "$SD_TOOLS/m7-source/carla-0.9.16" \
    --python "$PWD/build/m10-perception/cuda-venv/bin/python" \
    --fixture "$SD_TOOLS/m7-source/m7-1m-fixture" \
    --runtime "$run/runtime" --output "$run/trial" \
    --native-actual "$bin/m7_1g/m7_wheel_shadow" --startup-seconds 600 \
    --vehicle-substeps 320 --solver-work --held-steer-sleep --simulation-continuous \
    --cameras --ticks 4500 --route-profile "$i/scenarios/m8_straight30_v1.json" \
    --localization-gnss-hz 20 --localization profiles/m11-localization-v1.json control straight "$seed" \
    --classical profiles/m14-straight20-v1.json --metric-camera profiles/m11-metric-world-v1.json s01-20 \
    build/m10-resolution-v2/models/dfine-960.onnx build/m10-resolution-v2/models.json
  python3 "$i/audit_m11_classical.py" "$run/trial" --output "$run/audit" \
    --native-replay "$bin/m7_1f/m11_classical_replay"
  python3 "$i/audit_m7_1r_work.py" "$run/trial" --mutation-index 700 --output "$run/solver-audit.json"
done
```

검증에는 `audit/results.json`의 `passed`와 `solver-audit.json`의 `PASS_SOLVER_WORK_SINGLE_EV`를 함께 확인한다. 단독으로 물리 실행만 마쳤거나 보호 제동으로 멈춘 경우에는 정상 주행을 수용하지 않는다. 해시는 회차별 증거의 식별자다. 재실행하면 CARLA 프레임과 원본 시각은 달라질 수 있다.
