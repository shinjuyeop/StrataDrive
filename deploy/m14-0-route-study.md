# M14-0 노선과 정지거리 검토

2026-12-16 · 기준 소스 `0c843961` · [계산 결과와 입력 해시](m14-0-route-study.json) · [시험 계획](../docs/test-plan/m14-speed-protocol.md) · [ADR-0169](../docs/archive/design-decisions.md#adr-0169)

**첫 개발 대상은 Town06_Opt S01 직선의 20km/h Classical 기능 시험이다.** 노선 길이와 이상적인 직선 관측 범위에 여유가 있다. 검토 당시의 실행기와 계획 검증기는 이 속도를 허용하지 않았다. 이번 검토에서는 속도 제한을 변경하거나 차량을 새로 주행시키지 않았다.

후속 자료로 [20km/h 단독 주행 결과](m14-1-straight20.md)와 [연장 노선·장거리 관측 검토](m14-sight-distance.md)를 볼 수 있다.

## 거리 예산

[기존 계산 가정](m12-review.md#속도별로-필요한-여유-거리)에서 지연 0.45초, 이후 일정 감속 1m/s²를 사용했다. [제어기 기준 입력](../tests/integration/carla/m8_reference_feasibility.py)의 30km/h까지 20초 가속 기울기와 [기존 평가창](../docs/test-plan/scenario-baseline.md#common-inputs-and-measurement-rules) 15초를 적용했다.

| 목표 속도 | 가속 거리 | 2초 등속 진행 | 정지거리 예시 | 전방 거리 잔여분 | 직선 노선 필요 길이 |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 20km/h | 37.04m | 11.11m | 17.93m | +5.20m | 143.16m |
| 40km/h | 148.15m | 22.22m | 66.73m | −43.60m | 386.40m |
| 60km/h | 333.33m | 33.33m | 146.39m | −123.26m | 734.58m |

- 전방 거리는 [카메라 위치](../central/world_model/metric_world_model.hpp)와 [차량 앞단](../central/planning/classical_planner.hpp)을 모두 후륜 축 기준으로 맞췄다. 촬영 순간 정면 최대치는 `25 + 2.989 − 3.86 ≈ 24.13m`다. 잔여분은 여기서 `v × 0.45 + v² / (2 × 1)`과 정지 여유 1m를 뺀 값이다. 속도 `v`의 단위는 m/s다.
- 노선 필요 길이는 앞단까지 경로가 남도록 가속 거리, 정속 15초간 이동, 정지거리, 여유 1m와 앞단 3.86m를 합쳤다. 실제 구동 한계·저항·위치 및 거리 오차·연속 미검출·경사·곡선에서의 감속은 추가 검증 대상이다.
- 20km/h의 +5.20m는 가정에 따른 계산값이다. [현재 Planner](../central/planning/classical_planner.cpp)는 촬영 후 이동을 통로에서 차감하고 정지거리에도 원본 나이를 반영한다. 실제 장면의 통로 끊김과 여유, 제동력, 검증기 승인까지 별도로 측정해야 한다.

## 노선과 차량 외곽

CARLA Python SDK에서 원본 OpenDRIVE 해시를 확인했다. 차선으로 강제 투영하지 않고 현재 배포 경로가 읽는 2,432개 점의 도로·차선·교차로 여부를 대조했다. S02는 [배포용 시작점](../tests/integration/carla/m8_route_contract.py)인 160번부터 사용했다.

| 경로 | 길이 | 2m/s 대조군 | 20km/h 가정 | 판단 |
| --- | ---: | ---: | ---: | --- |
| S01 · Town06_Opt | 360.00m | 167/167 | 167/167 | 직선 기능 시험 후보. 40km/h 가정에서는 길이가 26.40m 부족하다. |
| S02 · Town04_Opt | 287.77m | 162/162 | 0/162 | 정지 지점의 차체 외곽이 직선형 관측 통로를 벗어난다. |
| M13 장거리 · Town04_Opt | 1,164.63m | 제외 | 제외 | 1,150개 점 중 227개가 교차로에 있어 첫 운행 조건과 맞지 않는다. |

표의 분모는 20km/h 기준 정속 구간 37.04~120.37m 안의 선분 중점 수다. 각 점에서 정확한 차선 중심과 접선 방향, 촬영 지연과 자세 공분산 0, 근거리 사각이 비어 있고 지면이 끝까지 관측되는 이상적인 조건을 두었다. [C++ 검사 도구](../tests/integration/carla/m14_route_probe.cpp)가 기존 `PlanningRoute::point`와 `footprint_supported`를 직접 호출했다.

1. **속도 상한 검사**는 원래 생성자로 수행했다. 두 노선 모두 2m/s를 받아들이고 20·40·60km/h를 거부했다.
2. **기하 검사**는 원래 경로에서 정지 예상 지점의 차량 모서리만 계산한다. 현재 계획기의 반응 항 0.25초와 장면 나이 0을 사용해 2m/s는 2.50m, 20km/h는 16.82m 앞을 검사했다. 앞쪽 1m 여유를 포함했다. 경로 끝을 넘는 표본은 의도한 위치를 검사할 수 없으므로 별도 계수했다. 이 검사는 계획 승인이나 센서 품질을 판정하지 않는다.
3. S02에서 현재 진행축에 수직인 방향으로 앞쪽 모서리까지 필요한 폭은 2m/s에서 1.023~1.025m, 20km/h에서는 2.143~2.149m였다. 등록 오차 여유를 더하기 전부터 [기본 반폭 1.25m와 확장 반폭 1.45m](../docs/interfaces/metric-world-model.md#독립-통로-관측과-m11-3-연결)를 넘었다. 이 수치는 차선 이탈량이 아니다. 곡선을 따라 관측된 지면과 차체가 지나는 영역을 대조하거나, 관측을 확보한 속도까지 미리 감속해야 한다.

S02 최대 이산 곡률은 0.005912/m다. 기존 횡가속 계수 0.75m/s²를 적용한 곡률만의 상한은 약 40.55km/h다. 가상의 60km/h 진입에서 그 속도까지 줄이려면 같은 가정으로 약 82.96m가 필요하다. 현재 전방 곡률 조회 거리는 8m다. 곡률에 따른 감속과 장애물까지의 가시거리를 독립적으로 확인한다.

## 기록에서 확인한 범위

- [M8 STOP30](../docs/test-plan/evidence/m8_stop30/README.md)의 원본 감사를 다시 실행해 기존 JSON과 일치함을 확인했다. 29.953km/h에서 정차 요청 후 8.478초에 정지했다. 요청 전후 3,627·3,628번 프레임에서 정지 4,475번까지의 후륜 축 진행 거리는 각각 35.358m와 35.275m였다. 시뮬레이션 시간의 단일 정상 정차다.
- [M13.24i](m13-24-active-endurance.md)의 0.5m/s 주행에서 영상 취득부터 계획의 첫 물리 적용까지 11,565개 표본의 p95는 159.069ms, 최대는 179.019ms였다. 위험 출현부터 유효 제동력 형성까지는 해당 속도에서 새로 측정한다.
- [기존 2m/s 직선](m12-4-runtime.md)은 21.360초 후 NX Plant 본문이 12.244ms 걸려 감시 기한을 초과했다. 당시 Host 기록 경로의 지연과 구분한다. [M13 남은 문제](../docs/project-status.md#남은-문제와-제한)와 함께 실시간 운행 전 확인할 사항이다.

## 구현 시 변경할 경계

| 경계 | 확인한 제약과 작업 |
| --- | --- |
| Host와 NX 실행 | [분산 실행기](m12_2r/run_integrated.sh)와 [ECU 실행기](m12_2r/run_ecus.sh)의 일반 속도 선택은 최대 2m/s다. 실시간 Planner는 0.5m/s로 제한되고 [계획 요청](m12_2r/live_planning.py)도 0.5를 전달한다. [사후 감사](m12_2r/audit_active_plan.py)의 저속 판정 대역을 새 시험에 재사용하지 않는다. |
| 계획·권한 | [경로 구성과 속도 계획](../central/planning/classical_planner.cpp)의 2m/s 상한, 자세 2.2m/s 검사, 25m 정지 계산과 [PlanGate](../central/safety/plan_gate.cpp)의 목표·궤적·이동량 검사를 같은 버전으로 묶는다. 속도 목표와 센서가 보고할 수 있는 측정 범위를 구분한다. |
| 제어·위치 | [SpeedPI](../central/longitudinal/speed_pi.hpp) · [Pure Pursuit](../central/lateral/pure_pursuit.cpp) · [관성 검사](../central/longitudinal/reference_feasibility.hpp) · [바퀴 속도 입력](../central/vehicle_state/localization.cpp)의 40km/h 경계를 확인한다. 40km/h 부근의 초과 응답과 60km/h 확장을 따로 평가한다. |
| 인지·학습 | [거리와 통로](../central/world_model/metric_world_model.cpp), [2m/s 학습 디코더](../physical_ai/learned_planner/model.py), [12m까지의 경로 특징](../central/planning/learned_planner.cpp)을 검토한다. 4302의 저속 성적은 고속 제어 권한의 근거로 쓰지 않는다. |

## 재현

저장소 루트에서 기본 계산과 회귀를 실행한다. 이 경로에는 CARLA 서버와 NX가 필요하지 않다.

```sh
cmake --preset host-test
cmake --build build/host-test --target m14_route_probe --parallel 4
python3 tests/integration/carla/test_m14_route_study.py -v
python3 tests/integration/carla/m14_route_study.py
```

보관한 전체 결과는 [SDK와 고정 지도](../docs/carla-guide.md#준비된-host-경로), [STOP30 원본](../docs/test-plan/artifact-storage.md)이 필요하다. 아래는 개발 Host의 설치 경로다.

```sh
tools=/d/shin/stratadrive-tools/m7-source
maps="$tools/carla-0.9.16/Unreal/CarlaUE4/Content/Carla/Maps/OpenDrive"
out=$(mktemp -d)
run=docs/test-plan/evidence/m8_stop30/stop30-01
python3 tests/integration/carla/audit_m8_stop.py "$run" --output "$out/stop.json"
cmp "$out/stop.json" "$run-audit.json"
"$tools/m7-nodrive-venv/bin/python" tests/integration/carla/m14_route_study.py \
  --opendrive "$maps" --stop30 > "$out/study.json"
cmp "$out/study.json" deploy/m14-0-route-study.json
```

기준 빌드에서 신규 시험 9건과 Host CTest 1,813건을 통과했다. 수치 비교의 범위는 위 소스·프로필과 지도에 한정된다.
