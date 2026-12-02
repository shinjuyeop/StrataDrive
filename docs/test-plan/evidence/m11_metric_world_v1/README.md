# M11-2 Metric World Model 기능 통합

**M11-2 CLOSED — Metric World Model Functional Integration.** 2026-12-02, CARLA
0.9.16 Town04_Opt에서 평면 검증 1회와 정지·이동 객체 각각 2회의 실제 센서
수집 및 인과적 native replay를 검증했다. [정량 결과와 원본 해시](results.json) · [사전 기준](../../m11-metric-world-protocol.md)

## 실제 영상과 좌표 검증

- 같은 MKZ에 2560×1536, 수평 FOV 90°, 동일 강체 장착값의 RGB·Depth를 붙였다.
  객체 실행에서 저장한 440쌍은 각각 동일한 episode, 두 sensor ID, 원래 frame,
  elapsed timestamp와 calibration을 통과했다. 원천 간격은 99.999997–99.999998ms였다.
  M10의 등록 D-FINE-M960 CUDA에서 검출한 뒤 M10 native 2D tracking을 적용했다.
- 독립 도로 평면의 중앙·가장자리 27점에서 BGRA depth를 해석했다. 광축 거리 해석의
  오차 p95는 0.021m, ray 길이 해석은 1.775m였다. 역투영 점의 3D 오차
  p95는 0.027m였다. 따라서 calibration 1은 광축 거리인 결과를 pinhole에 쓴다.
- 노출 후 4 physics frame의 공급 시각에서 처음 사용할 수 있다. native replay에서
  노출의 frame/ns에 해당하는 M11-1의 Valid EKF pose를 조회했다. 98쌍씩 총 392쌍의
  촬영 pose가 원래 native 기록과 일치했다. 초기 12쌍씩은 pose 초기화로 scene에
  사용하지 않았다. 별도 raycast·ActorSnapshot으로 평가 기준을 계산했다.
  [인터페이스](../../../interfaces/metric-world-model.md) · [독립 감사](../../../../tests/integration/carla/audit_m11_metric_world.py)

## 거리와 속도

아래 거리 오차는 카메라에서 보이는 대표 가시면까지의 수평 거리다. 독립 GT는 실제
ActorSnapshot의 OBB를 카메라에서 바라본 교차면으로 정의했다. 거리별 판정은 각 오차를
`max(0.35m, 0.05 × 실거리)`로 나눈 값의 nearest-rank p95에 적용했다.

| 거리 구간 (m) | metric/GT 표적 frame | coverage | 거리 오차 p95 (m) | 정규화 p95 |
| --- | ---: | ---: | ---: | ---: |
| [2, 5) | 98/98 | 100% | 0.270 | 0.773 |
| [5, 12) | 454/454 | 100% | 0.201 | 0.575 |
| [12, 25] | 354/354 | 100% | 0.073 | 0.105 |

월드 속도는 같은 track의 3–5개 원래 world 표면점에서 적합하고, 상대 속도는 촬영 시점
ego 움직임을 감산했다. 속도 분모는 연속 3장 이상 가시 원본이 있는 표적이다.
정지·이동의 각 그룹에서 모든 거리 구간에 표적 frame 30개 이상을 확보했다.

| 객체 조건 | 유효/예정 속도 표본 | coverage | 월드 속도 벡터 p95 (m/s) | 상대 속도 벡터 p95 (m/s) |
| --- | ---: | ---: | ---: | ---: |
| 정지 | 376/376 | 100% | 0.308 | 0.308 |
| 이동 | 506/506 | 100% | 0.319 | 0.320 |

![실제 RGB overlay, ego 통로와 uncertainty, 독립 GT와 추정 궤적](metric-scene.png)

![거리 구간별 p95 및 정지·이동 속도 오차](metric-errors.png)

## 관측 유효성과 경계

실제 Depth에서 검출을 지운 replay 3쌍은 `UnassociatedObject / Incomplete`였다.
도로 평면 원본 3쌍은 관측 가능한 범위에 `ClearObserved`를 기록했다. 어긋난 frame 3쌍과
Depth 누락 3쌍은 `Unavailable`이었다. 실제 네 객체 실행에서 검출에서 사라진 기존
track 6건을 `Lost`로 관측했다. 합성 시험은 앞 가림으로 인한 표면점 불연속, 동일 영상
재사용, 새 ID, 잘못된 clock/보정, pose 누락, buffer 길이와 원래 200ms 만료를 확인했다.
정지 seed 11의 원본 replay 110행을 byte 단위로 다시 확인했다.
[보고서](results.json) · [단위 시험](../../../../tests/unit/metric_world_model_test.cpp)

통로의 가시 시작과 연속 clear 구간은 후륜 축 기준이다. 근거리 사각, 가림 뒤, 기울어진
도로와 FOV 밖에서 이 프로파일의 통로 보장을 적용할 수 없다. class 외곽과 uncertainty는
표면 관측과 함께 제공하며 M11-3에서 차량 외곽 기준 1.0m 여유를 계산한다.
[소비 경계](../../../interfaces/metric-world-model.md#독립-통로-관측과-m11-3-연결)

## 회귀와 실행 기록

C++ 224개와 Python reader 4개가 통과했다. C++ 범위는 metric 6개, localization 5개,
native M7 기능 32개와 기존 2K 인지·속도·정지·배분·세션·gateway·보호·SocketCAN이다.
기존 독립 감사에서 네 객체 실행의 CAN/P05 Actual·물리 적용·EV 1,100구간씩을 확인했다.
측정된 캡처 서버 기동부터 종료까지의 wall time과 RGB 추론·Depth/RGB 보관을 포함한
배리어 시간은 [실행 결과](results.json)에 따로 기록했다. C++ fuse p95는 0.180–0.203ms의
Host replay 측정이며 디코딩·추론·배리어·실제 system end-to-end 지연은 별도 항목이다.

첫 plane 실행은 각 ray의 첫 충돌만 조회해 렌더에 보이지 않는 충돌 물체와 도로를
구분하기 어려웠다. 원본은 `plane-01`에 남겼다. `plane-02`의 모든 ray hit에서 도로
표면을 식별하고 짧은 수직 probe로 평면을 확인했다.

## 재현과 원본

`build/m11-metric-world/<run>/`의 `trial/rgb`·`trial/depth`에 압축 원본, 쌍별 manifest에
원본 BGRA SHA-256, `trial/localization-sensors.jsonl`과 `trial/trace.jsonl.gz`에 현장
입력·native pose·물리·CAN/Actual, `trial/metric-gt.jsonl`에 독립 평가 geometry를 보존했다.
요약·대표 그림은 저장소에 들어 있다. [원본 위치와 해시](results.json)

```sh
cmake --build build/m7-functional --target m11_metric_replay metric_world_model_test
run=build/m11-metric-world/moving-29
native=build/m7-functional/tests/integration/carla/m7_1f/m11_metric_replay
python3 tests/integration/carla/audit_m11_metric_world.py "$run/trial" \
  --native "$native" --scene "$run/scenes.jsonl" \
  --samples "$run/samples.jsonl" --output "$run/audit.json"
python3 tests/integration/carla/summarize_m11_metric_world.py build/m11-metric-world \
  --native "$native" --output build/m11-metric-world/recheck
```

새 센서 기록은 기존 M11-1 runner의 CUDA Python과 M8 직선 경로에 `--cameras`,
`--localization profiles/m11-localization-v1.json shadow straight 29` 및
`--metric-camera profiles/m11-metric-world-v1.json moving MODEL MANIFEST`를 함께
지정해 같은 profile로 얻는다. 이전 실행과 다른 runtime/output 경로를 사용한다.
