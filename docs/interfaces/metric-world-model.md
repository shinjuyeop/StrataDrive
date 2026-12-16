# M11-2 Metric World Model 인터페이스

Host의 `central/world_model/metric_world_model.hpp`가 CARLA Depth와 기존 M10
`Native2kReceiver`의 검출·2D track을 시간 정렬한다. 10ms 물리·Localization, RGB/Depth
10Hz와 노출 후 네 번째 물리 frame의 수용 배리어를 사용한다. 이 계약은 M11-3의 20Hz
Planner 입력이며 현재 Controller의 50Hz와 하위 권한·Actual 경로는 기존 계약을 따른다.
[시험 근거](../test-plan/evidence/m11_metric_world_v1/README.md)

## 입력과 자산

| 항목 | 계약 |
| --- | --- |
| RGB | 2560×1536 및 등록 D-FINE-M960 CUDA 출력. 기존 모델 hash, class filter, native track ID와 관측 history를 사용한다. |
| Depth | 같은 해상도, 수평 FOV 90°, 0.099999s 센서 설정. 원본 BGRA, 별도 sensor ID·수신 시각을 갖는다. Depth 버퍼는 `ingest()` 호출 동안 유효해야 한다. |
| Pair identity | Episode, ego ID, 두 sensor ID, epoch, clock, 원래 frame·취득 ns, calibration revision을 대조한다. 늦거나 역행·재생된 입력과 잘못된 해상도·buffer 길이·보정을 거절한다. |
| Pose | 해당 촬영 frame과 source ns를 `Localization::at_frame()`으로 조회한다. Valid 상태 및 같은 epoch·clock을 요구한다. 평가용 ActorSnapshot과 raycast는 독립 로그다. |

Calibration 1의 pinhole은 fx=fy=1280px, cx=1280px, cy=768px이다. 두 센서는 actor 기준
x=1.6m, z=1.7m, pitch=−5°에 강체로 부착한다. 그 장착값에서 고정 MKZ rear-axle offset을
빼서 ego 좌표로 옮긴다. 카메라 BGRA의 R/G/B를 낮은 자리부터 결합해 0–1000m **광축
거리**를 복원한다. pixel 중심에서 camera → ego (전방·좌측·위) → project world의
촬영 pose 순서로 변환한다.
[CARLA 0.9.16 Depth 규격](https://carla.readthedocs.io/en/0.9.16/ref_sensors/#depth-camera) · [Localization](localization.md)

## 장면과 track

- `MetricScene`은 pair, capture frame/source, 두 수신 벽시계, logical admission,
  calibration, expiry, `Observed / Incomplete / Unavailable`와 reason을 갖는다.
  expiry는 원본 촬영+200ms의 배타적 상한이다. 새 pair에서만 실제 관측을 갱신한다.
  수용 시각 전 또는 만료 이후의 조회는 유효한 장면을 반환하지 않는다.
- `MetricTrack`은 ID, class, 2D box, confidence, 촬영 pose의 ego/world 표면점,
  카메라에서 표면까지의 수평 거리, world/ego 상대 속도, uncertainty, 원래 frame·source·
  expiry를 전달한다. 면 위치는 class 중심 대신 Depth가 지지한 대표 가시면이다.
  ROI 폭 중앙 30%·높이 40–75%에서 9×9 표본을 얻고, 20개 이상 고유 픽셀의 가까운
  깊이 cluster를 선택한다. 센서 범위는 사전 판정에 등록한 2–25m다.
- 첫 관측과 속도 표본이 부족한 track은 `PositionOnly`다. 원래 시각의 연속된 3–5개 world
  표면점에서 선형 속도를 적합해 `PositionVelocity`를 생성한다. 단절, 유효 깊이 미지원
  또는 이전 관측과 맞지 않는 큰 기하 변화는 reason을 가진 `Unavailable`이다. 짧게
  보관한 관측 상실 ID는 원래 expiry까지만 남으며 다시 나타난 검출은 새 ID를 받는다.
- 위치 uncertainty는 depth spread, 고정 거리 floor, 촬영 pose 위치·yaw covariance를
  포함한다. 속도 uncertainty는 독립 구간 적합 residual과 floor를 사용한다. class의
  half length/width와 미확인 속도 상한은 보수적 외곽 priors다. 로컬라이저와 Depth가
  차량 외곽의 orientation을 직접 측정하는 범위는 포함하지 않는다.
- `relative(scene, track, current_pose, now, predict)`는 최신 pose의 원천이 유효할 때
  그 축의 상대 위치와, 속도가 확인된 경우에만 상대 속도를 반환한다. 선택형 상수속도
  외삽은 `predicted` 표시와 불확실성 증가를 적용한다. 관측 frame, source, expiry는
  원래 값을 유지한다.

## 독립 통로 관측과 M11-3 연결

통로는 평탄하고 ego에 정렬된 구간의 제약을 갖는다. 폭은 중심 ±1.25m다. 깊이 센서
전방 2m까지를 사각으로 보고 후륜 축 기준 약 4.99m로 제공한다. 1m 길이 구간마다
고정 횡방향 도로 표본 다섯 곳 중 네 곳 이상을 요구한다. 유효한 연속 구간의
`clear_to_m`와 관측의 끝 `far_limit_m`는 후륜 축 기준 전방 거리다. 독립적인 depth
표본에서 높이가 0.20–2.75m인 돌출의 지지를 검사하고, 검출 box와 거리로 일치한 경우에
객체와 연결한다. `ClearObserved / DetectedObject / UnassociatedObject /
InsufficientSupport / Invalid`와 첫 돌출 구간을 제공한다. 검출이 비어도 깊이가 빈
통로를 지지해야 `ClearObserved`가 된다. 가림 뒤를 포함한 지지 불충분 영역은
`clear_to_m`의 밖에 남는다.

M11-3은 촬영 장면과 현재 유효한 Localization을 독립 검증한다. 정차 여유 1.0m는
차량 외곽 기준이므로 후륜 축→차량 앞단 거리와 관측 불확실성을 별도로 반영해야 한다.
물체 위치는 가시면과 class 외곽 가정으로 사용하며 속도가 확인되지 않은 객체에는 이동
상한을 적용한다. 사각이나 관측이 부족한 곳에서 주행 통로의 여유를 확정할 수 없다.

최소 Host 소비 경계는 기존 native replay가 실행한다. Planner는 같은 타입으로 조회한다.

```cpp
const auto scene = world_model.snapshot(now_ns);
if (scene.status == MetricStatus::Observed) {
    for (std::size_t i = 0; i < scene.count; ++i) {
        if (const auto relative = world_model.relative(scene, scene.tracks[i],
                                                       latest_pose, now_ns)) {
            // Use the observed surface, velocity availability and original expiry.
        }
    }
    // Check scene.corridor independently before considering forward space.
}
```

[구현과 타입](../../central/world_model/metric_world_model.hpp) · [Host 소비·replay](../../tests/integration/carla/m11_metric_replay.cpp)

M11-3의 지정 평탄 곡선은 `WideFlatFixture`, [M14-1 직선](../../profiles/m14-straight20-v1.json)은
`WideStraightFixture`를 사용한다. 두 설정 모두 좌우 ±1.39m에서 추가
Depth 지면 표본을 수집한다. 기존 기본 열의 지원과 양쪽 추가 열을 모두 확인한 연속 셀에서
좌우 1.45m를 제공한다. 다른 M11-3 조건과 M11-2는 기존 `Standard`의 좌우 1.25m를
사용한다. [Classical Planner 통로 소비](classical-planner.md)

이 확장 통로에서 승용차·트럭의 `OutsideRange` 표시가 사라지면 [이전 상자의 깊이를 다시 검사한다](../archive/design-decisions.md#adr-0171). 같은 방향에 현재 차량 검출이 남고 기존 상자를 통과하는 모든 표본에서 25m보다 먼 유효한 깊이를 확인한 경우에만 별도 `Lost` 기록을 만들지 않는다. 직전 관측에서 거리를 측정한 차량이 사라진 경우와 깊이가 비어 있는 경우에는 기존 추적 상실 처리를 유지한다.

S01 직선에서는 [사라진 원거리 표시 한 개의 주변](../archive/design-decisions.md#adr-0172)까지 검사할 수 있다. 직전에 거리를 얻지 못한 `OutsideRange` 표시 한 개만 사라지고 150ms 안에 나머지 ID가 모두 유지된 경우에 적용한다. 속도가 확인된 승용차를 따라가는 동안에는 다음 세 가지가 달라진다.

- 새 ID의 검출은 독립적으로 처리한다. 사라진 표시의 거리 근거로 쓰지 않으며 해당 표시의 재검사를 막지도 않는다.
- 화면 가로축 44~56% 구간과 겹치지 않던 다른 `OutsideRange` 표시가 동시에 사라지면 그 표시는 원래 만료까지 `Lost`로 보존하고 중앙의 표시 하나만 검사한다. 이전에 거리를 측정했던 대상이나 중앙 영역의 다른 대상도 사라지면 이 예외를 적용하지 않는다.
- 같은 승용차를 계속 측정하는 중에 이미 그 차량과 중복으로 확인한 트럭 표시가 사라져도 원거리 상자 한 개를 검사한다. 트럭 표시는 원래 만료 시각과 함께 유지하며, 현재 승용차와 다시 대조한다. 다시 일치하지 않으면 추적 상실로 취급한다.

이전 상자의 네 변을 25m에서 보행자 3m/s, 승용차·트럭 8m/s로 이동할 때의 픽셀 수만큼 확장한다. [평탄한 직선에 원거리 차량 한 대만 관측되다가 검출이 없어진 경우](../archive/design-decisions.md#adr-0173)에는 가로 8m/s와 세로 4m/s를 적용한다. 100ms라면 좌우 41픽셀, 상하 21픽셀이다. 이 세로 여유는 카메라 자세와 원근의 변화를 고려한 시험용 가정이다. 검사 영역 전체가 화면 안에 있고 32,768픽셀 이내여야 한다. 노출 한 장에 한 영역만 확인하며 모든 픽셀에서 유효한 깊이를 요구한다.

원래 상자의 모든 픽셀에서 수평 거리가 25m를 초과해야 한다. 추가로 넓힌 부분에도 원칙적으로 같은 조건을 적용한다. 단, 차량 표시가 사라지고 다른 승용차 한 대가 계속 관측되면 확장 부분에 그 승용차가 들어올 수 있다. 4회 이상 관측해 전진 속도 0.40m/s 이상을 확인했고, 가까운 픽셀이 모두 현재 승용차 상자 안에 있으며, 측정 표면보다 0.30m 앞에서 2.70m 뒤까지의 범위에 있어야 한다. 승용차 추적과 깊이 통로는 유지한다. 설명되지 않는 가까운 픽셀이 하나라도 있으면 기존 추적 상실 처리를 유지한다.

### S01에서 승용차와 트럭이 겹치는 경우

S01 직선에서 거리를 측정한 표시가 승용차와 트럭 하나씩인 경우만 다룬다. 거리가 측정되지 않은 다른 표시는 원거리 여부와 추적 상실을 별도로 검사한다. 승용차는 네 번 이상 관측했고 현재 속도를 측정할 수 있어야 한다. 월드 X축 속도가 0.40m/s 이상이고 두 상자의 IoU가 0.90 이상이며 측정한 표면의 위치 차이가 0.15m 이내일 때 트럭에 `CoincidentVehicleLabel`을 기록한다. 원본 검출과 깊이 통로는 그대로 둔다.

다음 노출에서 트럭 표시만 사라지면 같은 승용차 ID가 유지되고 이전 노출에서도 중복이 확인됐는지 검사한다. 관측 차이가 150ms 이하이고, 현재 승용차 속도로 이전 시각의 위치를 계산해도 같은 거리와 상자 겹침 조건을 만족해야 한다. 사라진 표시의 원천과 만료 시각은 유지한다. 별개 차량의 진입과 가림은 이 시험의 범위 밖이다.

두 노출에서 승용차와 트럭 분류가 서로 바뀌고 한 번에 한 차량만 측정된 경우도 검사한다. 양쪽 모두 깊이 통로에 연결된 관측이어야 한다. 직전 추적에서 3회 이상 측정한 전진 속도가 0.40m/s 이상이고 150ms 이내에 새 ID로 첫 측정이 들어오면, 직전 속도로 계산한 현재 표면과 새 측정의 거리 차이 0.15m 이하와 상자 IoU 0.90 이상을 요구한다. 조건을 만족하면 이전에 측정한 위치와 새 측정으로 속도를 다시 계산한다. 새 ID·분류·시각·만료를 유지한다. 상자 위치만 같고 깊이가 다르면 별도 대상으로 처리한다.

### S01에서 차량 검출이 한 번 비는 경우

직전 노출에서 움직이는 승용차 한 대를 네 번 이상 관측했고 현재 검출 목록이 비어 있어도 깊이 통로에는 장애물이 남을 수 있다. 150ms 안에 받은 현재 깊이 영상에서 직전 상자 중앙의 9×9 격자 81개를 검사한다. 모두 2~25m이고 광축 깊이의 최댓값과 최솟값 차이가 0.30m 이내여야 한다. 중심 표면이 첫 장애물 칸에 있고 직전 속도로 계산한 위치에서 0.15m 이내인 경우에만 `DepthConfirmedLoss`로 표시한다.

이전 승용차의 상태는 `Unavailable`이며 원래 ID와 만료를 유지한다. 깊이 통로에도 `UnassociatedObject`를 유지한다. [계획기는 감속만 허용한다](classical-planner.md#정속-선행차-추종). 이 관측으로 속도 이력을 추가할 수 없으며 연속된 빈 검출에는 적용하지 않는다.

## 80m 직선 관측

[연장 직선 시험](../test-plan/m14-speed-protocol.md#40kmh-직선-단독-주행과-입력-상실)의 `LongStraightFixture`는 2560×1536 원본 깊이 영상만 사용한다. 고정된 장착 위치에 대해 노면 높이가 일정하다고 가정하면 가감속 시 영상에서 멀리 있는 노면의 투영 위치가 달라진다. 각 노출에서 카메라 전방 3.5~11.5m의 여덟 행에 걸쳐 56개 점을 읽고 앞뒤 표본의 기울기와 높이 차의 중앙값을 구한다. 기울기 절댓값 0.01, 높이 보정 0.02m와 개별 잔차 0.01m를 넘기면 관측을 거부한다. 지난 노출의 추정값은 재사용하지 않는다.

전방 2~80m 구간에서 지면을 1m마다 9점씩 확인한다. 반폭 1.65m 안에서 안쪽 5점 중 4점 이상과 양쪽 1.39m 및 1.60m의 네 점이 연속으로 관측돼야 한다. 같은 평면에 대해 높이 0.20~2.75m에 있는 전경을 별도로 검사한다. 25m 이전은 기존 16픽셀 간격을 유지하고 이후는 중앙 좌우 96픽셀에서 두 픽셀 간격으로 읽는다. 같은 칸에서 세 점 이상 확인한 최초 전경과 지면 지지가 끊긴 지점 중 가까운 쪽에서 관측을 끝낸다. 원거리 지면 확인만으로 차량 또는 보행자 식별을 판정하지 않는다.

### 직선 바깥에서 사라진 차량 표시

연장 직선에서는 옆에서 차량이나 사람이 진입하지 않도록 월드를 격리한다. 직전 영상에서 승용차 또는 트럭으로 분류했지만 현재 영상에서 식별자가 사라졌을 때만, 원래 경계 상자와 주변의 현재 깊이를 검사한다. 이전에 거리를 측정했다면 물체의 반폭과 측면 위치 표준편차 두 배를 포함한 외곽이 이미 바깥에 있어야 한다.

- 최대 150ms의 실제 노출 간격에 수평 8m/s와 수직 4m/s를 적용해 검사할 픽셀 범위를 넓힌다. 거리 하한 50m로 시작하고 한 점이라도 가까우면 25m와 12.5m 순으로 하한을 낮춰 더 넓은 영역을 다시 읽는다.
- 잘린 상자, 유효하지 않은 깊이, 한쪽 면에 속하지 않는 상자와 통로를 침범한 픽셀은 거부한다. 모든 픽셀이 통로 반폭과 노출 간 수평 이동 여유 밖이어야 한다. 원래 상자 안쪽 픽셀에는 차량 반폭도 추가한다.
- 노출당 최대 두 건을 검사한다. 이 방식의 한도는 건당 누적 32,768개 픽셀이다. 증명이 부족하면 소실된 물체로 남긴다. 성공하면 `DepthOutsideCorridor`로 기록하고 원래 만료를 유지한다. 상대속도를 만들거나 현재 통로의 장애물을 지우지 않는다.

[독립 평가](../../tests/integration/carla/m14_long_range.py)는 원래 관측 식별자와 상자를 대조하고, 현재 영상으로 측면 검사와 통로 내 첫 돌출물을 다시 계산한다.

거리가 측정된 차량이 화면 옆으로 빠지는 경우에는 별도 검사를 쓴다. 주변 검사 범위 중 **차로에서 멀어지는 쪽**만 화면 경계에서 자를 수 있다. 원래 상자 전체와 차로 방향, 위아래 여유는 그대로 확인한다. 6.25m 기준으로 넓힌 범위가 바깥쪽 경계를 넘는 경우에 한한다.

- 최대 262,144개 픽셀을 모두 읽는다. 구멍이 있거나 차로 쪽 여유가 영상 중심을 넘거나 상하단에서 잘리면 이 검사를 통과할 수 없다.
- 원래 상자 안의 모든 현재 반환점이 카메라 전방 6.25m 이상이고 측면으로 5.25m보다 멀어야 한다. 이 거리는 통로 반폭 1.65m에 원래 유효기간 0.20초와 반응 0.25초 동안 8m/s로 이동할 수 있는 3.60m를 더한 값이다. 주변 모든 점에는 통로 반폭과 실제 노출 간의 수평 이동 여유를 적용한다.
- 증명이 부족하면 `Lost`와 원래 만료를 유지한다. 이때에도 독립적인 [계획 시점의 측면 위치](classical-planner.md#40kmh-직선) 검사를 수행한다. 거리 측정 이력이 없는 상자는 이 두 방법을 쓸 수 없다.
