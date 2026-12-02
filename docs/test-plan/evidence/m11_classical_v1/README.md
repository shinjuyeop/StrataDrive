# M11-3 Classical Planner 기능 통합

[사전 기능 판정 기준](../../m11-functional-protocol.md#폐루프-필수-시나리오) ·
[구현 계약](../../../interfaces/classical-planner.md) · [실행 프로파일](../../../../profiles/m11-classical-v1.json)

CARLA 0.9.16, Town04_Opt, 전용 MKZ/NoDrive 320 substep, 10ms simulation clock,
GNSS/IMU/Wheel EKF, 2K RGB와 Depth 10Hz, M11 Classical Planner 20Hz, M8 Controller
50Hz에서 기능을 검증했다. 카메라 입력은 원래 촬영 frame에서 4개 물리 frame 뒤의 barrier에
도달한다. 수십 ms 이상의 벽시계 수집·추론 시간과 시험의 simulation-time 기준은 독립이다.

**M11-3 CLOSED — Classical Planner Functional Integration**

## 실제 폐루프 판정

seed 11·29로 조건별 독립 episode를 실행했다. F01 plateau는 9–12초, F04 plateau는
18–21초다. F03 네 실행에서 원본 StopLease·ACK, 60ms 이상 정차 확인, BMS HV-off와
Complete, 완료 뒤 마지막 1초 정차를 확인했다. 정상 시험의 보호 전환은 0건이었다.

| 조건 | seed | 독립 측정 | 판정 |
| --- | ---: | --- | --- |
| F01 | 11 | 진행 15.10m · plateau 속도 MAE 0.007m/s · 최고 2.035m/s | 통과 |
| F01 | 29 | 진행 15.11m · plateau 속도 MAE 0.006m/s · 최고 2.033m/s | 통과 |
| F02 | 11 | 진행 15.12m · 횡오차 p95/최대 0.027/0.030m · 헤딩 p95 0.34° · 조향 0.10rad, slew 1.00rad/s | 통과 |
| F02 | 29 | 진행 15.13m · 횡오차 p95/최대 0.043/0.043m · 헤딩 p95 0.62° · 조향 0.10rad, slew 1.00rad/s | 통과 |
| F03 차량 | 11 | 접근 1.51m/s · 정상 제동 28ms · 물리 정차 1.61s · 최소 여유 4.45m | 통과 |
| F03 차량 | 29 | 접근 1.51m/s · 정상 제동 28ms · 물리 정차 1.61s · 최소 여유 4.44m | 통과 |
| F03 보행자 | 11 | 접근 1.52m/s · 정상 제동 68ms · 물리 정차 1.63s · 최소 여유 4.46m | 통과 |
| F03 보행자 | 29 | 접근 1.52m/s · 정상 제동 68ms · 물리 정차 1.63s · 최소 여유 4.45m | 통과 |
| F04 | 11 | 추종 속도 차 MAE 0.014m/s · 외곽 간격 p95/최소 3.09/3.07m | 통과 |
| F04 | 29 | 추종 속도 차 MAE 0.015m/s · 외곽 간격 p95/최소 3.10/3.09m | 통과 |

정상 17,800개 물리 구간을 포함해 19,100개 구간에서 단일 Plant Adapter와
CAN/P05·wheel Actual·solver/EV 정산을 독립 감사했다. 정상 실행의 2,328개 계획
release는 같은 입력의 두 Native replay와 온라인 출력이 일치했다. 촬영 장면의 최대 나이는
142.000ms, Controller 사용 시 계획 나이는 최대 40.0ms, wheel 원천 나이는
최대 12.001ms였다. 원래 RGB·Depth 1,910쌍의 frame과 시각을 대조했다.

카메라 상실 시험은 예정된 입력 3쌍을 차단했다. 원래 장면 만료 8.0ms 전에 다음 10ms
배분 슬롯을 덮을 수 없어 보호를 선택했다. 208ms에 Brake Actual 1MPa와 구동 토크 절댓값 1N·m 이하를 함께 관측하고 정차했다. 영상 77쌍이
복구된 뒤까지 보호 상태가 유지됐다.

카메라 barrier의 벽시계 지연 p95는 정상 episode별 427–532ms였다.
전용 서버 시작·종료를 포함한 벽시계 시간은 128.8–324.9초였으며, 개별 실행
시간과 출처별 age 분포는 [결과 JSON](results.json)에 있다. 기능 판정은 simulation-time으로 했다.

## 그림과 초기 실패

- [직선](f01.png), [곡선](f02.png), [정지 차량](f03-car.png), [보행자](f03-pedestrian.png),
  [선행차](f04.png)
- [보행자 원본 RGB 재생](f03-pedestrian.gif)
- 첫 F03 실행은 Native가 내보낸 CARLA 증빙에 StopLease·ACK가 빠져 인계가 중단됐다.
  원본을 재생해 3개 요청과 3개 ACK를 확인한 뒤 다시 실행했다.
- 첫 F04는 적분 구간의 도착 속도가 마지막 관측 셀의 제동 여유를 넘겨 보호를 선택했다.
  적분 후 남는 제동 거리를 제한한 뒤 원본 재생과 실제 실행을 대조했다.
- F02 seed 29의 처음 실행은 좁은 통로에서 미래 차체 외곽 지원을 증명하지 못했다. 같은 원본
  Depth에 두 열을 추가한 재생에서 해당 frame에 161/161 지면 표본을 확인했고 두 seed를
  넓어진 관측 방식으로 반복했다.
- 정지 차량 seed 29의 초기 실행은 현재 차량 가시면과 겹치는 단절 박스를 별개 위험으로
  판단해 보호를 선택했다. 폐쇄 배치의 중첩 가시면 판정으로 그대로 남은 Depth 경계를 검증한
  뒤 독립 episode를 다시 실행했다. 초기 실행과 재생 결과는 같은 원본 루트에 보존했다.

## 회귀와 재사용

영향 범위 CTest 85/85개를 통과했다. 전체
CTest는 1722/1723개를 통과했고,
`M4AsyncRuntime.TransportTraceCorrelatesOriginalAuthorityWithoutChangingPhysicalResponse`는 기준 커밋 `a431d25b`에서도
동일하게 실패했다. M11-2의 원본 110쌍을 기본 통로로 재생해 확장 전과 동일한 scene 출력을
확인했다. 새 통로는 등록된 평탄 곡선의 관측만 지원한다. 다른 도로의 사각이나 가림에는
동등한 원본 관측과 별도 검증이 필요하다.

## 장면과 관측 지원

MKZ의 bbox를 기록하여 rear axle 기준의 명목 차체 외곽 앞 3.86m, 뒤 1.20m, 좌우 0.94m를
대조했다. Depth 지면 통로는 후륜 축 앞 4.99m부터 기본적으로 좌우 1.25m를 지원한다.
F02에서는 좌우 ±1.39m의 추가 표본 두 열을 모두 검증한 연속 셀에 한해 지원 폭을
±1.45m로 넓혔다. 사각 적용은 폐쇄 시험 도로의 초기 배치와 표적 진입 조건에 의존한다. 매 release에 현재
pose와 궤적 지점을 원래 capture ego frame으로 옮겨 외곽, 불확실성, 1m 예비 거리,
정차 위치를 검증했다. 첫 지면 지원 공백 및 depth 돌출 셀은 관측 범위를 끊는다. 객체는
가시면·class extent·2σ를 함께 쓰며 속도 미확정 상태에는 class별 이동 범위를 적용한다.

## 재현과 원본

기존 [M7 전용 실행기](../../../../tests/integration/carla/m7_1o_run.py)의
`--localization PROFILE control ROUTE SEED --classical profiles/m11-classical-v1.json
--metric-camera profiles/m11-metric-world-v1.json CASE MODEL MANIFEST`로 실행한다. F03 보행자 조건은 M7 NoDrive의 보행자 fixture를 포함한 CARLA
모듈로 실행한다. 바인딩의 원본 물리 frame에서 900 tick 후 같은 표적의 이동 입력을 끊는다.
다른 조건은 기존 CARLA 모듈을 사용한다. CARLA와 M7 도구의 경로 및 10ms solver 옵션은 M11-2와 동일하다. `CASE`와 tick/route는
시험 프로파일을 따른다.

```bash
cmake -S . -B build/m7-functional -DSTRATADRIVE_M7_FUNCTIONAL_TESTS=ON
cmake --build build/m7-functional --target m7_wheel_shadow m11_classical_replay m7_functional_test
python3 tests/integration/carla/audit_m11_classical.py <trial> --output <audit> \
  --native-replay build/m7-functional/tests/integration/carla/m7_1f/m11_classical_replay
python3 tests/integration/carla/audit_m7_1r_work.py <trial> --mutation-index 700 --output <solver-audit.json>
python3 tests/integration/carla/plot_m11_classical.py <trial> <audit> <summary.png> \
  --replay-gif <original-frame-clip.gif>
```

상실 실험은 `--classical-dropout`으로 실행하고, 독립 solver 변조 감사의 표본은 보호 전
이동 구간의 `--mutation-index 400`을 사용한다.

원본은 `build/m11-classical/`의 각 실행별 `trial/`에 보존한다. 정확한 경로는
결과 JSON의 `raw_directory`와 `audit_directory`에 있다. `trace.jsonl.gz`에 원래 M7/P05
CAN, 세션·의존성·권한·solver/EV settlement, Controller와 20Hz 계획 기록이 있다.
`metric-pairs.jsonl`의 원본 frame, RGB·Depth SHA-256, detector 입력과 처리 시각은 `rgb/`,
`depth/` 원본에 연결된다. 센서 로그는 `localization-sensors.jsonl`이다. 원본 독립 평가는
`metric-gt.jsonl`, `classical-target-gt.jsonl` 및 추출한 `audit/evaluation-only.jsonl`에
남겼다. 독립 episode ID와 실행 binary의 hash는 runtime manifest와 원본 메타데이터에 있다.

`audit/teacher-replay-input.txt`는 원래 계획 release 입력을 보존한다. Native replay의 두
출력은 일치해야 하며 실제 온라인 계획과 release별 21점, 타깃, 위험도, 성공/거절 이유까지
대조한다. `audit/teacher-features.jsonl`는 한 episode 안의 12행과 padding mask를 가진다.
M11-4는 검증된 조건별 로그로 수집 파이프라인을 확인하고 episode·route family가 분리된
48/12/12 수집과 GT risk labeling을 진행한다.
