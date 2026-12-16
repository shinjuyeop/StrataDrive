# 20km/h 직선에서 보행자가 횡단할 때의 제동

2026-12-16 · M14-1 Host 기능 SIL · [측정값과 원본 해시](m14-1-crossing.json) · [시험 조건](../docs/test-plan/m14-speed-protocol.md#20kmh-직선에서-보행자가-횡단하는-경우) · [ADR-0172](../docs/archive/design-decisions.md#adr-0172)

**최종 두 회차에서 Classical이 횡단 중인 보행자를 인식해 정상 정차했다.** 첫 거리 관측의 카메라 노출부터 제동압 45kPa까지 약 120ms가 걸렸다. 두 회차 중 가장 가까운 간격은 보행자가 차로에 있을 때 11.51m, 차로를 벗어난 뒤 7.37m였다. 보호 전환 없이 정차를 유지하고 고전압을 차단했다. 시간은 CARLA 시뮬레이션 시계 기준이다.

![횡단 보행자가 차로에 들어온 시점부터 본 차량 속도, 두 대상 사이 간격과 보행자 위치](../docs/media/carla/crossing20.svg)

[그래프 읽기](../docs/media/carla/README.md#횡단-중인-보행자와의-간격) · [재현 방법](#재현)

## 언제 보행자를 봤고 언제 제동했나

Town06_Opt S01에서 보행자 한 명이 차량의 출발 위치에서 143.5m 앞, 왼쪽 3.5m에서 기다렸다. [시험용 모듈](../tools/carla/m7_nodrive/M7NoDrivePort.cpp)이 물리 시계 29.80초에 오른쪽 1.2m/s 이동을 지시했다. [단독 주행](m14-1-straight20.md)의 예약 정차는 껐다. 주행 제어기는 보행자의 이동 시각이나 실제 위치를 받지 않았다.

시드 11에서 보행자 외곽이 차로에 처음 닿은 순간을 0초로 삼았다. 간격은 차체와 보행자의 방향을 반영한 두 외곽 사이의 최단 수평 거리다. 카메라에서 보행자 표면까지의 거리와 구분한다.

| 상대 시각 | 원본 기록으로 확인한 사건 | 간격 |
| ---: | --- | ---: |
| −13.120초 | 화면에 온전히 들어온 투영 상자가 64픽셀 이상이고 중심 깊이가 보행자 외곽 안에 들어온 첫 노출 | 98.51m |
| −9.120초 | 보행자 RGB 검출과 투영 상자의 IoU가 처음 0.30 이상인 노출 | 76.46m |
| 0.000초 | 보행자 외곽이 차로 왼쪽 경계에 진입 | 25.83m |
| 0.380초 | 첫 유효 거리 관측. 프레임 3,228에서 추정 24.65m, 실제 표면까지 24.59m | 23.71m |
| 0.422초 | Classical의 정차 계획 594 승인 | — |
| 0.432초 | 제어기가 첫 정상 정차 요청 발행 | — |
| 0.440초 | 해당 요청의 조향·제동·구동 응답이 물리에 처음 반영됨 | 23.38m |
| 0.500초 | 같은 관측에서 나온 네 번째 요청으로 제동압이 45kPa에 도달 | 23.05m |
| 1.620초 | 보행자 중심이 차로 중심선을 통과 | 17.40m |
| 3.230초 | 보행자 외곽이 차로에 걸쳐 있던 마지막 표본 | 11.51m |
| 6.200초 | 차체와 바퀴가 모두 정지 | 7.37m |
| 6.990초 | 정지 확인과 제동 인계를 마치고 고전압 차단 완료 | 7.37m |

보행자는 25m 관측 범위에 들어오기 전부터 화면에 나타났다. 최초 가시 확인부터 제동까지 13.62초에는 멀리서 기다리던 시간도 포함된다. 제동 반응은 원본 노출에서 계획 승인까지 약 42ms, 승인에서 제동압 45kPa까지 약 78ms로 나눠 측정했다. 두 번째 구간에 적용한 기준은 230ms다. 계획 승인과 요청 시각에는 정확히 일치하는 물리 표본이 없어 간격을 비워 뒀다.

## 두 회차 비교

[같은 배치와 이동 시각](../profiles/m14-crossing20-v1.json)을 사용하고 위치 추정용 GNSS 잡음 시드를 바꿨다. 20Hz GNSS 측정 900개와 10Hz RGB·Depth 450쌍을 회차마다 기록했다. D-FINE M960으로 2,560×1,536 원본 영상의 보행자를 검출했다.

| 측정 항목 | 시드 11 · `m141ped-f` | 시드 29 · `m141ped-e` |
| --- | ---: | ---: |
| 정속 10초 동안 최대 속도 오차 | 0.046km/h | 0.046km/h |
| 정차 요청 직후 첫 물리 표본 속도 | 19.977km/h | 19.980km/h |
| 요청 직후 첫 물리 표본의 보행자 속도 | 1.199m/s | 1.199m/s |
| 첫 RGB 검출 당시 외곽 간격 | 76.46m | 80.89m |
| 첫 관측 거리의 절대 오차 | 0.055m | 0.058m |
| 차로 진입부터 제동압 45kPa까지 | 500ms | 500ms |
| 계획 승인부터 제동압 45kPa까지 | 78ms | 78ms |
| 제동압 45kPa에 도달했을 때의 간격 | 23.05m | 23.04m |
| 정차 요청부터 차체·바퀴 정지까지 | 5.768초 | 5.758초 |
| 요청 직후 첫 표본부터 정지까지 이동 거리 | 16.13m | 16.08m |
| 차로 점유 중 최소 간격 | 11.51m | 11.53m |
| 전 구간 최소 간격 | 7.37m | 7.41m |
| 후륜 축에서 보행자 최근접 지점까지 최소 전방 거리 | 11.08m | 11.12m |
| 정차 요청부터 고전압 차단 완료까지 | 6.558초 | 6.548초 |
| 고전압 차단 뒤 정지 유지 | 6.58초 | 6.59초 |
| 온라인과 일치한 계획 재생 수 | 713건 | 713건 |
| 깊이 영상으로 재확인한 원거리 표시 | 9건 | 8건 |
| 보호 제동 구간 | 0개 | 0개 |
| 영상 쌍 처리 대기 p95 · 벽시계 | 443.4ms | 455.6ms |
| 45초 모의 주행의 전체 실행 시간 · 벽시계 | 404.9초 | 418.4초 |

두 회차 모두 정차 요청 전에 사용할 수 있던 2~25m 범위의 노출은 한 쌍이었다. 그 노출에서 검출과 거리 측정이 모두 성공했다. 보행자는 [정지 차량](m14-1-stopped-car.md)과 달리 속도를 추정할 때까지 기다리지 않고 첫 거리 관측부터 정차를 요청할 수 있다. 첫 RGB 검출 시점은 같은 시드 11의 개발 회차와 최종 회차에서도 달랐다. 이 차이를 GNSS 잡음의 영향으로 단정할 수 없고, 두 번의 주행으로 다양한 장면에서의 검출률을 추정할 수는 없다.

## 개발 중 발생한 세 번의 보호 정차

물리 정산은 세 회차 모두 통과했다. 보호 제동으로 멈춘 회차는 정상 정차 성공 횟수에서 제외했다.

| 회차 | 관측과 조치 |
| --- | --- |
| `m141ped-a` | 보행자가 왼쪽에서 대기하는 동안 RGB 검출이 잠시 끊겼다. 유효 거리 범위 밖의 표시가 추적 상실로 바뀌어 차량과 보행자 사이 65.65m에서 보호 제동이 시작됐다. 이때까지 보행자의 거리를 제어용으로 측정한 적은 없었다. |
| `m141ped-b` | 정상 제동이 시작된 뒤 보행자를 계속 추적하는 동안 먼 승용차 표시가 한 프레임만 나타났다. 표시가 사라지자 간격 8.67m에서 보호로 전환했다. 다음 깊이 영상의 확장 영역 10,368픽셀에서 광축 깊이 최솟값은 약 36m였다. |
| `m141ped-d` | 시드 29에서 차량 표시가 먼저 사라지고 다음 프레임에 대기 중인 보행자 표시가 사라졌다. 이전 추적 상실 기록까지 세어 두 건이 동시에 사라졌다고 판단해 간격 48.46m에서 보호로 전환했다. 같은 코드의 시드 11인 `m141ped-c`는 통과했지만 최종 비교에서는 제외했다. |

[거리 추정기](../central/world_model/metric_world_model.cpp)는 S01 직선에서 원거리 표시 한 개만 사라진 경우에 한해 현재 깊이 영상으로 그 주변을 확인한다. 연속한 두 노출에서 실제 검출된 ID를 비교하고 이전 프레임에서 넘어온 추적 상실 기록은 원래 만료 시각까지 별도로 유지한다. 나머지 ID가 모두 유지되고 직전 관측의 사유가 `OutsideRange`여야 한다. 100ms 동안의 이동 여유로 보행자는 16픽셀, 차량은 41픽셀씩 상자를 넓힌다. [검사 영역 전체](../docs/archive/design-decisions.md#adr-0172)가 유효하고 25m를 넘어야 해당 표시를 종료한다. 가까운 픽셀이나 깊이 누락이 하나라도 있으면 추적 상실을 유지한다. 사라진 ID의 수명과 제동 중 계획 검사는 그대로 유지한다.

시드 29의 재시험에서도 같은 순서로 검출이 끊겼다. 프레임 2,757에서 보행자와 차량이 함께 검출됐고 2,767에서는 보행자만 검출됐다. 2,777에서는 둘 다 검출되지 않았다. 보행자 주변 3,312픽셀을 현재 깊이 영상에서 다시 확인한 결과 최소 수평 거리는 36.66m였다. 그다음 노출에서 보행자를 다시 검출했다.

보행자 동작도 원본으로 검증했다. 첫 회차는 35.64초까지 걷도록 지시했지만 35.17초가 속도 0.1m/s를 넘은 마지막 표본이었다. 두 번째부터는 차로를 완전히 벗어난 뒤인 35.00초에 정지를 지시했다. CARLA의 보행자는 정지 명령 뒤 약 0.14초 동안 감속했다. 처음 가정한 0.05초 이내 정지는 이 동작과 맞지 않았다. [횡단 평가](../tests/integration/carla/m14_crossing.py)는 명령 직전까지 정속을 유지했는지, 해당 틱부터 감속해 가속 없이 0.25초 안에 멈추는지 확인한다. 차량의 정차 시간과 간격 기준은 유지했다.

## 검증과 한계

- [정차 원인 검증](../tests/integration/carla/m14_obstacle.py)에서 실제 보행자와 일치하는 검출, 거리, 승인 계획과 첫 정차 요청을 연결했다. 두 회차 각각 RGB 450개와 Depth 450개의 압축을 풀어 크기와 SHA-256을 확인했다. 계획 입력을 두 번 재생해 온라인 결과와 대조했다.
- [물리 검증](../tests/integration/carla/audit_m7_1r_work.py)에서 각 회차의 4,500개 구간에 적용된 명령과 응답, 유효기간, 바퀴의 일과 배터리 정산을 확인했다. 회전된 두 외곽 사이의 간격을 다른 물체의 좌표계에서 꼭짓점별로 다시 계산했다. 9,000개 표본에서 두 계산의 차이는 모두 10⁻⁹m 미만이었다.
- 개발 중 통과했던 시드 11과 최종 시드 29 기록에서 대상 ID와 이동 속도, 최소 간격, 검출, 요청 프레임, 계획 만료, 제동 출처, 관측 수, 물리 응답, 깊이 파일 해시를 각각 바꾼 열 가지 경우 모두 평가가 거부됐다. 기존 S01 단독 주행과 정지 차량, M11 평탄 곡선과 저속 보행자·정지 차량의 평가 결과는 보관본과 일치했다.
- M14 Python 테스트 29개가 통과했다. 첫 Host CTest에서 1,821개 중 `M4GuardWall`의 `monitor` 한 건이 실패했다. [테스트의 예정된 지연 주입](../tests/unit/m4_fault_test.cpp)은 1.2초였지만 첫 고장은 약 0.936초에 기록됐다. 원인은 확정하지 못했다. 코드와 시간 기준을 바꾸지 않고 단독 5회와 같은 병렬도(`-j 3`)의 전체 재실행 1,821개가 모두 통과했다.
- Host 기능 SIL은 한 단계의 계산을 기다린 뒤 다음 물리 구간을 진행한다. 시뮬레이션에서 명령 만료까지 남은 최소 1ns는 벽시계 지연을 감당할 여유로 해석할 수 없다. 이 시험은 고정한 직선과 가림 없는 보행자 한 명에 한정한다. 근거리 사각으로의 돌발 진입, 횡단 이후 재출발, 선행차 추종, Learned 제어와 Host–Orin NX 실시간 주행은 별도 검증이 필요하다.

## 재현

[단독 주행의 준비 및 빌드](m14-1-straight20.md#재현)를 마친 뒤 저장소 루트에서 실행한다. `SD_TOOLS`와 `SD_RESULTS`에는 각각 도구와 외부 결과 디렉터리의 절대 경로를 지정한다. CARLA를 모두 종료한 상태에서 시작한다. [시험용 모듈 빌더](../tools/carla/m7_nodrive/build_endurance.py)는 원본 해시를 확인하고 새 디렉터리에 복사본을 보관한다. 아래 블록은 회차별로 모듈을 설치하고 종료 시 원본으로 복구한다.

```bash
set -eu
i=tests/integration/carla
bin=build/host-test/$i
engine="$SD_TOOLS/UnrealEngine_4.26"
source_dir="$SD_TOOLS/m7-source/carla-0.9.16"
out=$(mktemp -d "$SD_RESULTS/s01-crossing.XXXXXX")
module=(python3 tools/carla/m7_nodrive/build_endurance.py
        --engine "$engine" --source "$source_dir" --output "$out/module")
"${module[@]}"
export VK_ICD_FILENAMES=/usr/share/vulkan/icd.d/nvidia_icd.json
export PYTHONPATH="$PWD:$PWD/tests/integration/perception"
for seed in 11 29
do
  run="$out/seed-$seed"
  mkdir "$run"
  (
    "${module[@]}" --install
    trap '"${module[@]}" --restore' EXIT
    python3 "$i/m7_1o_run.py" \
      --engine "$engine" --source "$source_dir" \
      --python "$PWD/build/m10-perception/cuda-venv/bin/python" \
      --fixture "$SD_TOOLS/m7-source/m7-1m-fixture" \
      --runtime "$run/runtime" --output "$run/trial" \
      --native-actual "$bin/m7_1g/m7_wheel_shadow" --startup-seconds 600 \
      --vehicle-substeps 320 --solver-work --held-steer-sleep --simulation-continuous \
      --cameras --ticks 4500 --route-profile "$i/scenarios/m8_straight30_v1.json" \
      --localization-gnss-hz 20 --localization profiles/m11-localization-v1.json control straight "$seed" \
      --classical profiles/m14-crossing20-v1.json --metric-camera profiles/m11-metric-world-v1.json s01-20-crossing \
      build/m10-resolution-v2/models/dfine-960.onnx build/m10-resolution-v2/models.json
  )
  cmp "$out/module/original.so" "$source_dir/Unreal/CarlaUE4/Plugins/Carla/Binaries/Linux/libUE4Editor-Carla.so"
  python3 "$i/audit_m11_classical.py" "$run/trial" --output "$run/audit" \
    --native-replay "$bin/m7_1f/m11_classical_replay"
  python3 "$i/audit_m7_1r_work.py" "$run/trial" --mutation-index 700 --output "$run/solver-audit.json"
  PYTHONPATH="$i:$PYTHONPATH" python3 - "$run/trial" <<'PY'
from pathlib import Path
import sys
from audit_m11_metric_world import read_pixels
from evidence_io import json_rows

trial = Path(sys.argv[1])
pairs = list(json_rows(trial / "metric-pairs.jsonl"))
assert len(pairs) == len({p["frame"] for p in pairs}) == 450
for pair in pairs:
    for kind in ("rgb", "depth"):
        image = pair[kind]
        assert image["path"] == f"{kind}/{pair['frame']}.bgra.gz"
        read_pixels(trial, image)
PY
done
```

`audit/results.json`에서 `passed`, `obstacle.crossing.passed`, `obstacle.matched_stop_plan`, `normal_stop.passed`가 참이고 `protection_intervals`가 0인지 확인한다. `solver-audit.json`의 상태는 `PASS_SOLVER_WORK_SINGLE_EV`여야 한다. 회차마다 프레임 번호와 시계의 시작값은 달라질 수 있다.
