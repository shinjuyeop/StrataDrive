# M11-1 위치 추정 인터페이스

적용 범위는 CARLA 0.9.16의 Town04_Opt, 기존 MKZ/NoDrive와 solver wheel, 10ms
물리 격자를 사용하는 simulation-time 기능 프로파일이다. 운행 중 목표 속도는 2.0m/s
이하다. [설계](../architecture/m11-planning.md#localization) · [시험 프로파일](../../profiles/m11-localization-v1.json)

## 입력과 원천

| 입력 | 구성과 변환 |
| --- | --- |
| GNSS | `sensor.other.gnss`, 10Hz. 안테나를 rear axle에서 전방 0.40m에 강체 장착한다. 위·경도·고도는 원본 로그에 기록한다. 지도 SDK의 역변환으로 수평 project-world `(x, −y)`를 얻는다. 위·경도 노이즈는 이 지도에서 수평 표준편차 약 0.08m에 해당하도록 변환한다. |
| IMU | `sensor.other.imu`, 100Hz, rear axle과 차체 축에 정렬해 강체 장착한다. 전방 가속도 x는 m/s², project yaw rate는 UE gyro z의 부호를 뒤집은 rad/s다. x 가속 노이즈 0.05m/s², gyro z 노이즈 0.003rad/s와 UE bias +0.005rad/s를 설정한다. |
| Wheel / Actual | 기준 source는 동일 CARLA physics snapshot으로 증명한 좌·우 후륜 solver ω다. 뒤 타이어 반지름 0.355m를 사용해 전진 속도로 환산한다. 50Hz 제어기의 wheel/Actual·BMS 검사는 기존 CAN/P05 수신과 배분 경로에 있다. |

Sensor callback의 frame·elapsed timestamp를 소유자가 실제 물리 snapshot과 대조한다.
센서 payload와 ground truth 평가 로그는 전달 경로가 분리되어 있다. Native estimator는 원래
acquisition ns와 epoch·clock·frame을 사용하며 수신 벽시계는 오프라인 분석용이다.

## C++ 상태와 소비

`central/vehicle_state/localization.hpp`의 `LocalizationFrame`에 한 물리 frame의
`LocalizationStamp`와 optional `LocalizationImu`, `LocalizationFix`, `LocalizationWheel`을
전달한다. `step()`은 timestamp 차이로 prediction과 update를 진행한다. 상태는
`[x, y, yaw, velocity, gyro_bias]`이며 x/y는 project world에서 후륜 축 중심, yaw는 좌회전
양수의 rad다. 공개 출력 `LocalizationSnapshot`은 5×5 covariance, 보정한 yaw rate, 관측별
원천 ns, 마지막 fix의 innovation 게이트에 쓰는 2차원 NIS 및 validity와 reason을 제공한다.
`gnss_nis`는 fix를 처리한 frame에 실린다.

- 최초 250ms는 센서 부착/settling 구간이다. 이후 정지 wheel에서 GNSS 고유 fix 10개와
  gyro 80개 이상으로 위치·gyro bias를 초기화한다. yaw는 동결된 시작 경로 접선이다.
- Midpoint yaw·가속도 기반 평면 prediction으로 상태와 covariance를 진행한다. Wheel은
  전진 속도의 스칼라 update, GNSS는 안테나 lever arm을 포함한 위치 update다. 두 update는
  Joseph covariance 식을 적용한다. GNSS 관측 표준편차는 차체 평면 근사 오차 여유를 포함한
  0.10m이며 NIS가 9.21을 넘는 fix는 원천 시각을 갱신하지 않는다.
- 현재 estimator는 IMU ≤20ms, wheel ≤30ms, GNSS <150ms의 원천 age를 검사한다.
  GNSS 150ms 이상부터 `Degraded`, 250ms 이상에서 `Unavailable`이다. 필수 입력의
  만료와 identity/순서·수치 오류는 해당 epoch에서 고정된다.
- Controller는 제어 release에서 `valid_at(now_ns)`를 확인한 뒤 `RoutePose`에 원래 epoch,
  frame, source를 전달한다. 초기 정지 구간은 기존 제어기에서 속도 0과 정차 유지로 운용한다.
  추정 준비 뒤 기존 Pure Pursuit·SpeedPI·가용력 제한을 사용한다. 무효 상태를 처음 확인한
  제어 release에 기존 VehicleCoordinator 보호를 선택한다. 입력 복구는 보호를 해제하지 않는다.
- M11-2의 시간 정렬은 `at_frame(frame, source_ns)`를 사용한다. 32개 frame의
  순환 슬롯에 저장한 정확히 일치하는 유효 추정만 반환한다. Epoch 전환 시 history를
  지운다. Metric fusion 호출자는 scene 및 현재 상태의 별도 유효성 계약을 적용한다.

[구현](../../central/vehicle_state/localization.hpp) · [M11-1 결과](../test-plan/evidence/m11_localization_v1/README.md)

## M14의 건조 노면 제동 보정

40km/h 및 격리한 60km/h 실험용 프로필에서만 `compensate_braking_slip`을 활성화한다. CARLA의 동일 차량, 타이어, 노면에서 20Hz GNSS와 100Hz IMU·휠을 사용하는 설정이다. 기본 M11, M14의 20km/h 시험과 M13 실시간 실행은 이 보정을 사용하지 않는다.

[카메라 상실 시험](../test-plan/m14-speed-protocol.md#40kmh-직선-단독-주행과-입력-상실)의 보호 제동에서 후륜 회전으로 환산한 속도가 차체 속도보다 약 2.5% 낮았다. 종가속도 평균이 −1.65~−1.72m/s²였던 구간에서 미끄러짐 비율을 감속도 크기로 나눈 값은 약 0.015s²/m였다. 이 값을 건조 노면의 1차 근사 계수로 고정했다. 보정에 쓴 주행과 별도로 정상 제동 중 유효성을 잃은 기록에서 오차 변화를 확인한다.

1. IMU 종가속도를 시정수 80ms의 1차 필터로 평활한다. 세션 시작 시 누적 상태를 지운다.
2. 현재 IMU와 전진 휠 속도가 모두 있고 평활 가속도가 −0.5m/s²보다 작으면 추정 미끄러짐 비율을 감속도 크기의 0.015배로 둔다. 보정 범위는 4%까지다. 다른 구간에서는 이 감속 보정을 적용하지 않는다.
3. 위치 추정의 속도 관측에만 휠 속도를 `1 − 미끄러짐 비율`로 나눈 값을 사용한다. 센서 원본, 제어기의 휠 피드백, CAN 명령과 평가용 차체 속도는 그대로 둔다. GNSS의 NIS 9.21, 150ms와 250ms 판정, 원천별 유효시간과 원래 휠 입력 범위도 유지한다.

이 보정은 젖은 노면, 잠김, ABS 동작이나 다른 차량의 미끄러짐을 판별하지 않는다. 감속도와 미끄러짐의 관계가 다른 환경에는 별도 검증이 필요하다.

## 격리 직선에서 두 차축과 각속도 사용

[60km/h 프로필](../test-plan/m14-speed-protocol.md#60kmh-격리-직선)에서는 같은 물리 표본에 들어 있는 앞바퀴 속도를 추가로 사용한다. 현재 IMU가 있고 평활 가속도가 −0.5m/s² 이상이며 전진 중 앞바퀴 속도가 뒷바퀴 속도의 96% 이상 100% 미만이면 위치 추정에 앞바퀴 속도를 쓴다. 감속 보정과 두 차축 선택은 동시에 적용되지 않는다. 양쪽 차축에 각각 유한성과 60km/h 범위를 검사한다. 원본 후륜 피드백과 휠 시각은 그대로 유지한다.

새 IMU 관측을 받은 예측 단계에서는 각속도의 표본 분산에 시간 간격의 제곱을 곱해 방향 공분산을 전파한다. 시뮬레이터의 고정 편향에는 추가 랜덤 워크를 넣지 않는다. 편향의 초기 불확실성과 이동 중의 GNSS 갱신은 유지한다. [같은 센서 기록 재생](../../deploy/m14-3-localization.md)에서 방향 오차에 따른 정차 경로 이탈과 구동 중 위치 편향을 각각 확인했다.
