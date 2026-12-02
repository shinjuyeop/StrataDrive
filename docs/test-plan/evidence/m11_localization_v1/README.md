# M11-1 Localization 기능 통합

**M11-1 CLOSED — Localization Functional Integration.** 2026-12-02, CARLA 0.9.16
Town04_Opt에서 독립 shadow 두 실행과 추정 pose 폐루프 네 실행을 수용했다. GNSS·IMU
누락 시 기존 중앙 및 하위 보호를 거쳐 물리 정차했다.
[정량 결과와 원본 SHA-256](results.json) · [사전 기준](../../m11-functional-protocol.md#단계와-종료-기준)

## 실제 센서 및 추정

M7의 MKZ/NoDrive·10ms physics·solver 320 step과 M8의 Town04_Opt S02 경로를
재사용했다. 해당 경로의 직선·곡선 구간과 우회전 부호 확인 구간을 별도 프로파일에
등록했다. 가용력 governor, SpeedPI, Pure Pursuit와 하위 authority/Actual 경로를 사용했다.
장애물 없는 제한된 11초 시험에서 계획은 최고 2.0m/s를 요청한다.
[시험 프로파일](../../../../profiles/m11-localization-v1.json) · [위치 추정 계약](../../../interfaces/localization.md)

- 각 정상 실행의 원본 IMU는 1,100건, GNSS는 110건이다. ns로 환산한 취득 간격은
  IMU 9.999999–10.000000ms, GNSS 99.999997–99.999998ms다. 두 센서의 frame과 원래
  elapsed timestamp가 물리 snapshot과 일치했다.
- GNSS는 rear axle 전방 0.40m에 장착했다. 센서 단독 좌·우 시험의 투영 위치와 독립
  안테나 위치 오차 p95는 약 0.21m였다. IMU 전방 가속 평균은 정지 약 0.011m/s²,
  가속 구간 약 0.325m/s²였다. project gyro의 평균은 좌회전 양수, 우회전 음수였고
  실제 자세 변화와 일치했다. 후륜 solver 속도의 차체 전진 속도 대비 오차 p95는 약 0.019m/s였다.
- 장착 직후 IMU 가속에 큰 과도값을 관측했다. 원본을 보존하고 첫 250ms를 추정 초기화에서
  제외했다. 이어 정지 구간의 원래 GNSS fix 10개와 IMU gyro 80개 이상으로 시작 위치와
  bias를 추정했다. EKF는 midpoint 운동 prediction, wheel 속도 update, 안테나 lever arm을
  반영한 GNSS 위치 update 및 Joseph covariance를 사용한다. ActorSnapshot은 평가 로그에
  기록했다. [코드](../../../../central/vehicle_state/localization.cpp)

## Shadow와 실제 추정 pose 폐루프

수치는 각 실행의 예정 50Hz 제어 release에서 얻은 nearest-rank p95다.
Shadow는 지도 곡률과 기존 속도 제어를 사용했다. 폐루프 네 실행은 모두 초기
Pure Pursuit 진입 gate를 충족하고 440회에 원천 시각이 유효한 EKF pose를 공급했다.

| 모드 | 경로 | seed | pose coverage | 위치 오차 p95 (m) | yaw 오차 p95 (°) | 속도 오차 p95 (m/s) | 진행 (m) | 횡오차 p95 (m) |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| shadow | straight | 11 | 440/440 | 0.031 | 0.358 | 0.020 | — | — |
| shadow | curve | 11 | 440/440 | 0.032 | 0.348 | 0.020 | — | — |
| control | straight | 11 | 440/440 | 0.031 | 0.360 | 0.020 | 11.44 | 0.017 |
| control | straight | 29 | 440/440 | 0.051 | 0.439 | 0.020 | 11.44 | 0.041 |
| control | curve | 11 | 440/440 | 0.032 | 0.347 | 0.020 | 11.44 | 0.022 |
| control | curve | 29 | 440/440 | 0.052 | 0.439 | 0.020 | 11.44 | 0.042 |

각 폐루프의 원본 CAN/P05 및 Actual, NoDrive 물리 적용과 solver/EV 정산 1,100구간을
[기존 독립 감사](../../../../tests/integration/carla/audit_m7_1r_work.py)로 확인했다.
승인 실행의 벽시계 소요는 서버 기동부터 종료까지 49.4–53.0초였다. 판정 시각은
원래 simulation clock을 사용한다. 명목 주행 구간 이후의 안전 종료에는 기존 owner의
pause/clear 경계를 사용했다.

![곡선 seed 29의 추정 경로, 오차, covariance, GNSS innovation과 상태](curve.png)

## 고장과 보호

원래 센서 취득을 계속 기록하면서 native estimator 입력에서 해당 stream을 제외했다.
무효를 처음 판정한 Controller release에 보호를 선택했고, 이후의 정상 명령과 pose 사용은
0건이었다. 센서 공급이 재개된 뒤에도 보호가 유지됐다. 아래 지연은 simulation time이며,
보호 Actual은 원본 receipt에서 |torque|≤1N·m와 pressure≥1MPa가 함께 적용된 첫
물리 구간이다. 정차는 차체 속도 ≤0.05m/s의 첫 관측이다.

| 입력 상실 | 보호 선택 | 보호 Actual까지 (ms) | 물리 정차까지 (ms) | 보호 물리 구간 |
| --- | --- | ---: | ---: | ---: |
| GNSS | 첫 무효 판정 release | 208 | 1118 | 373 |
| IMU | 첫 무효 판정 release | 208 | 1108 | 377 |

곡선 shadow 원본을 재생해 native 출력 1,101건을 동일하게 재현했다. 같은 기록에서
GNSS 150/250ms 경계, IMU 20ms, wheel 30ms, 잘못된 epoch/clock과 시각 역행을
검사했다. 독립 단위 시험은 wheel replay, source 경계의 양쪽, yaw wrapping, 직선·회전
수식과 covariance 양의 정부호, GNSS NIS outlier를 검사했다.
[감사 도구](../../../../tests/integration/carla/audit_m11_localization.py) · [정량 근거](results.json)

![GNSS 입력 상실, 보호 선택과 위치 추정 상태 전환](gnss-dropout.png)

## 회귀와 실행 기록

C++ 218개와 Python 원본 reader 4개가 통과했다. C++ 범위는 Localization 5개, M7
기능 fixture 32개와 속도 요청, 배분, NormalStop, session, gateway, 2K 수신, 제어
복구 및 SocketCAN이다.

첫 우회전 센서 시도는 1,157구간을 기록한 뒤 말기 감속에서 native 보호로 종료됐다.
센서 판정과 차량 통합 판정을 따로 보존했다. 이후 고정 속도 유지 구간으로 11초
프로파일을 등록하고 좌·우 센서 공통 기준을 재확인했다. 첫 곡선 seed 29 폐루프는
1,100구간과 차량 검증을 끝냈으나 CARLA server 종료가 SIGSEGV여서 재현 횟수에서
제외했다. 동일 seed의 새 episode가 차량·서버 종료를 모두 통과했다.
[모든 시도의 판정과 원본 해시](results.json)

M11-2는 `LocalizationSnapshot`과 `at_frame(frame, source_ns)`를 사용해 RGB/depth
촬영 시각의 rear-axle pose를 조회할 수 있다. 이번 수용 범위는 Town04_Opt의 지정
평면 저속 경로다. 전체 ODD·실차 및 M12 실시간 수용은 후속이다.
[인터페이스](../../../interfaces/localization.md)

## 재현과 원본

원본은 저장소 작업공간의 `build/m11-localization/<run>/`에 있다.
`trial/localization-sensors.jsonl`에 실제 센서 원본, `trial/trace.jsonl.gz`에 독립 GT,
native 출력과 실제 물리 receipt를 보존했다. `server-trial.json`은 실행 provenance 및
벽시계 자료를 담는다. [실행별 원본 위치와 해시](results.json)

```sh
cmake --build build/m7-functional --target m7_wheel_shadow m7_functional_test localization_test
root="$PWD"
tools=/d/shin/stratadrive-tools
run="$root/build/m11-localization/reproduce-curve-29"
python3 tests/integration/carla/m7_1o_run.py \
  --engine "$tools/UnrealEngine_4.26" \
  --source "$tools/m7-source/carla-0.9.16" \
  --python "$tools/m7-source/m7-nodrive-venv/bin/python" \
  --fixture "$tools/m7-source/m7-1m-fixture" \
  --runtime "$run/runtime" --output "$run/trial" \
  --native-actual "$root/build/m7-functional/tests/integration/carla/m7_1g/m7_wheel_shadow" \
  --startup-seconds 600 --vehicle-substeps 320 --solver-work --held-steer-sleep --nullrhi \
  --simulation-continuous --ticks 1100 \
  --route-profile tests/integration/carla/scenarios/m8_curve30_v1.json \
  --localization profiles/m11-localization-v1.json control curve 29
python3 tests/integration/carla/audit_m11_localization.py "$run/trial" \
  --output "$run/audit.json" --plot "$run/trajectory.png"
python3 tests/integration/carla/audit_m7_1r_work.py "$run/trial" \
  --mutation-index 500 --output "$run/work.json"
```
