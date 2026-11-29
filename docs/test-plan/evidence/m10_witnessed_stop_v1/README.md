# M10 보행자 입력의 실제 제어 수용과 같은 차량의 재가입

기준은 `main`의 `3c960318`이다. 기존 시험에서는 기한 내 보행자 결과 260건 중 4건이 실제 제어 시점의 장면 검증과 기한을 통과했다. 정상 주행 제어기에 전달된 결과는 0건이었다. 이번 시험에서는 정상 주행 중인 차량의 제어기가 검증된 보행자 박스를 받아 정지 요청을 수용하는지, 그 요청이 물리에 어떤 영향을 주는지, 입력 만료 후 같은 차량이 다시 주행할 수 있는지를 측정했다. [기준 시험](../m10_source_witness_v1/README.md)

## 시험 조건과 판정 방법

- Host SIL, CARLA 0.9.16, RTX 3090, 2560×1536 RGB 카메라 목표 10Hz, 기존 6개 영역 배치 검출기, CPU 상한 70%를 사용했다. 물리 월드에서 기록한 원본과 렌더 월드에서 촬영한 노출의 일치 여부를 독립적으로 확인한다.
- 물리 5ms, 검출 소켓 조회 5ms, 차량 제어 20ms를 사용한다. 보호가 필요한 경우 실제 제동 ECU, Drive ECU와 PhysX 응답을 기록한다. 주행 중인 차에 보행자 클래스 결과가 있고 독립 원본·시각 증명이 같은 노출을 지목할 때 기존 `VehicleCoordinator::receive_stop`에 전달한다. 거리나 충돌 시간을 2D 박스로 추정하지 않는다.
- 원본 취득, 콜백, 최신 차량 상태 수신과 물리 모델 시각의 기한을 제어 서비스에서 다시 확인한다. 100ms에 도달하면 만료한다. 정상 정지 자식 명령의 기한도 원본을 넘을 수 없다. 이 유한 시나리오에서 세션당 첫 정상 정지 요청 한 건을 추적한다. 정상 입력 수용, 해당 입력에서 유래한 정상 제동 Actual, 입력 만료 후의 보호 제동은 각각 원본 기록으로 확인한다.
- 02~04는 5ms 물리 프레임 100개마다 처음 24개, 05부터는 처음 64개를 상세 대조했다. 05에서는 같은 주기에 조회와 제어가 겹치면 5ms 조회를 먼저 수행했다. 동일한 보행자 접근 시나리오에서 실제 정상 주행을 확인한 뒤에만 요청을 보낸다. [주행 조건](../../../../tests/integration/carla/scenarios/m10_pedestrian_stop_v1.txt)
- 같은 actor·물리 세대에서 정지와 네 바퀴 속도, 보호 제동, 영 토크, 열린 접촉기와 HV 차단을 확인한 뒤 새 전역 INIT를 시작한다. 이전 보호 신호는 계속 래치된다. 새 세션의 접촉기 개방·방전 요청은 Power ECU가 확인한 INIT에서 발행하고, 전원 측정에는 이 요청의 실제 시각을 사용한다. 이후 주행에는 새 세션의 ACK, 운행 허가, CAN 명령·Actual이 필요하다.

## 실행 기록

| 실행 | 실측 결과 | 판정 |
| --- | --- | --- |
| 01 | 6,000 물리 구간. 기한 내 수신 271건 중 비어 있지 않은 결과 57건. 장면과 기한을 통과한 제어 주기 9회 모두 빈 결과. 정상 정지 수용 0건 | 물리 구간의 누락·지연 0. 실행 후 동결 소스 대조에서 파일 변경이 검출되어 전체 실패. [실행](trial-01/run.json) · [수신](trial-01/packets.json) · [제어 주기](trial-01/releases.json) |
| 02 | 원본 물리 프레임 722, 렌더 프레임 69의 보행자 박스를 110번째 제어 주기에 수용. 수용 확인 당시 취득 후 91.844ms, 직전 차량 속도 0.263m/s, 토크 135Nm | 원본 입력 만료 후 보호를 선택해 188.681ms 후 0Nm·0.9MPa 이상, 643.694ms 후 정지. 만료 전 해당 부모 명령이 만든 정상 제동 Actual은 0건. [물리 반응](trial-02/response.json) |
| 03 | 최초 주행 준비 중 서비스 한 번이 41.706ms 소요. 물리 2구간에서 감시 기한 위반으로 종료. 인지 수용 0건 | 재가입 미실행. 이 시험으로 두 번째 수정의 효과를 판단할 수 없다. [서비스 원문과 실패](trial-03/run.json) |
| 04 | 6,000구간, 기한 내 보행자 수신 263건. 장면 검증까지 통과한 단 한 번의 정상 제어 주기에 네 바퀴 속도가 모두 0이었다. 수용 0건 | 3.392초에 credit/gate 보호 진입. 슬롯 누락·지연과 물리 중 기한 초과는 모두 0건. [물리](trial-04/physical.json) · [제어 주기](trial-04/releases.json) |
| 05 | 30초, 6,000구간. actor 86·세대 1에서 epoch 42와 43 각각 새 보행자 결과를 수용했다. 정상 물리 구간은 각각 92개와 103개였다 | 동일 차량 재가입과 새 입력 수용 확인. 정상 정지 부모에 연결되는 기한 내 물리 Actual은 두 세션 모두 0건. [양쪽 수용](trial-05/response.json) · [물리 감사](trial-05/physical.json) |
| 06 | 카메라 목표 10Hz 유지, 렌더러 상한만 120에서 240으로 변경. 100ms 미만 보행자 수신 257건. 상세 검증과 기한을 통과한 한 주기에는 정상 권한이 닫혀 있었다. | 수용 0건. 1.171초에 credit/gate 보호 진입. 물리 6,000구간과 native 60,002회 정확 재생. 이 상한은 채택하지 않았다. [실제 수신](trial-06/packets.json) · [제어 주기](trial-06/releases.json) · [물리](trial-06/physical.json) · [재생](trial-06/replay.json) |

02에서는 같은 actor 86, 물리 세대 1에서 새 전역 INIT 후 epoch 43의 8개 ACK를 확인했다. 새 세션의 전원·배터리 의존 시각은 INIT보다 0.509ms 앞선 이전 코일 명령에 묶여 있었다. 587구간에서 실행이 끝났고 두 번째 세션의 정상 주행은 없었다. 원래 서비스 5,920회와 물리 587구간을 당시 바이너리로 재생하여 모든 기록 열이 일치했다. [새 세션 기록](trial-02/native-rejoin.json) · [전원 의존 시각](trial-02/native-startup.json) · [원본 재생](trial-02/replay.json) · [종료 사유](trial-02/run.json)

## 같은 차량의 두 세션

05에서는 취득 후 91.938ms에 첫 정상 정지 요청을 수용했다. 만료 후 0.404ms에 보호를 선택했다. 그 시점부터 188.277ms 뒤 토크가 0Nm이고 압력이 0.9MPa 이상이었고, 468.676ms 뒤 차량이 정지했다. 원래 보호 신호가 래치된 채 같은 actor 86, 물리 세대 1에서 상위 epoch 43의 전역 INIT와 8개 ACK를 확인했다. [원래 노출과 검출](trial-05/native-pedestrian-stop-exposure.json) · [제어기·제동 응답](trial-05/response.json)

새 세션에서 정지 위치로부터 6.29mm 이동했고 정상 토크 135Nm, 차체 속도 0.0508m/s, 양쪽 뒷바퀴 각각 약 0.1473rad/s를 기록했다. 재가입 후 새 물리 프레임 1147에서 얻은 보행자 박스를 96.413ms에 수용했다. 이 두 번째 입력의 만료 후에도 제동과 정지를 확인했다. 이번 회차에서 재출발 속도 0.1m/s 초과는 관측되지 않았다. [정지·재출발 위치와 속도](trial-05/rejoined-motion.json) · [새 노출과 검출](trial-05/native-rejoined-stop-exposure.json)

05에서 원래 취득 후 기한 내 보행자 박스는 261건이었다. 정상 권한과 장면·기한이 모두 맞은 실제 제어 주기는 5회였다. 정상 요청 수용은 주행 중 세션마다 1회였다. 예정된 감시 슬롯 150,020개에서 누락·지연 0개, 기한이 지난 물리 구간 0개였다. 실제 시각·센서·원래 물리를 재생한 60,004회 native 호출에서 불일치는 0개였다. [실수신](trial-05/packets.json) · [주기별 판정](trial-05/releases.json) · [원래 시각 재생](trial-05/replay.json)

등록한 같은 검출기로 원본 2K BGRA를 다시 추론해 박스의 클래스·점수·좌표 목록 전체를 대조했다. 라이브 추론과 정확히 일치한 프레임은 02의 26장, 05의 269장, 06의 270장이었다. 05에서는 이전 세션 패킷 한 건이 세션 검사에서, 다른 한 건이 INIT 이전 시각 검사에서 배제됐다. [02 검출 재생](trial-02/box-replay.json) · [05 검출 재생](trial-05/box-replay.json) · [06 검출 재생](trial-06/box-replay.json) · [패킷 판정](trial-05/packets.json)

## 미달 항목

05의 두 노출은 같은 장면에 대한 정상 요청으로 수용됐지만, 수용 확인부터 원본 기한까지 각각 8.062ms와 3.587ms만 남았다. 두 번째는 물리 한 구간(5ms)보다 짧았다. 기한 안에 정지 부모와 CAN 명령·Actual을 연결해 실제 제동 압력 상승이나 구동 토크 감소를 확인한 구간은 두 세션 모두 0개다. 실제 감속과 정지는 입력이 만료된 첫 서비스에서 선택한 보호 명령에 연결된다. 06에서도 이 항목은 충족하지 못했다. [수용 시각·원권한·물리 응답](trial-05/response.json)

## 검증과 원본 복원

native 바퀴·시각·수신기 회귀 46개, AsyncOwner·인지 IPC 관련 CTest 22개, Python 장면 메일박스 11개·렌더 출처 15개·종료 처리 4개가 통과했다. 시뮬레이터가 새 주행 허가를 받기 전에는 등록된 상위 세션의 접촉기 개방·방전 요청만 통과하는지 검사했다. 모든 실행 후 원본 자산 13,947개와 CPU 상한 100%를 확인했다. [05 복원 기록](trial-05/run.json) · [06 복원 기록](trial-06/run.json)

## 재현과 원본

실행별 `case.json`에는 정확한 실행 인자와 동결 SHA-256이 있고, `freeze.json.gz`에는 소스·실행 파일·모델별 해시가 있다. 05는 렌더러 상한 120, 기존 6개 영역 배치, 상세 대조 폭 64, 독립 전원·주행 제어기를 사용한다. 물리 감사, 박스 원본 감사, 정지 반응 조회 순서로 다음 도구를 실행한다. [원본 물리 감사](../../../../tests/integration/carla/audit_m7_wall_carla.py) · [원본 장면 대조](../../../../tools/m10_audit_wall_visual_samples.py) · [박스와 장면 연결](../../../../tools/m10_audit_native_render_boxes.py) · [제어 주기 재구성](../../../../tools/m10_audit_render_releases.py) · [정지와 재가입 판정](../../../../tools/m10_audit_witnessed_stop.py)

등록된 Host 자산을 가진 개발 PC에서 05 조건을 다시 실행하는 명령이다. 실행 ID와 빌드 출력에는 새 경로를 지정한다. 과거에 만들었던 모듈을 사용할 때는 `manifest.json`의 `wall_rejoin_sample_width`도 확인한다.

```bash
py=build/m10-perception/cuda-venv/bin/python
out=build/m10-rejoin-reproduction
cmake -S . -B "$out/native" -G Ninja -DCMAKE_BUILD_TYPE=Release \
  -DSTRATADRIVE_M7_FUNCTIONAL_TESTS=ON -DSTRATADRIVE_PERCEPTION_TESTS=ON
cmake --build "$out/native" --target m7_carla_wall_owner m7_wall_startup_replay m7_wheel_test
"$py" tools/carla/m7_nodrive/build_visual_inspect.py \
  --engine /d/shin/stratadrive-tools/UnrealEngine_4.26 \
  --parent build/m10-camera-phases-v1/module-03/manifest.json --output "$out/module" \
  --wall-wheel-observation --wall-scene-samples --deferred-wall-samples --wall-rejoin
"$py" tools/m10_quality_shadow_trial.py m10-quality-shadow-rejoin-reproduction \
  --quality-views 0 1 3 5 7 9 --fitted-views --reuse-view-outputs --batch-views \
  --early-yolo --edge-consensus --render-box-trace --source-witness --visual-witness \
  --pedestrian-stop --wall-rejoin --skip-spectator-draw --renderer-max-fps 120 \
  --camera-phase-build "$out/module" --resource-profile profiles/perception-endurance-host-v6.json \
  --native-binary "$out/native/tests/integration/carla/m7_1g/m7_carla_wall_owner"
```

원본 실행 묶음과 영상은 각 실행의 보관 기록에 적힌 Host 경로에 있다. 압축을 풀어 모든 원본 BGRA와 변환한 RGB의 SHA-256을 대조했다. [01 보관](trial-01/archive.json) · [02 보관](trial-02/archive.json) · [03 보관](trial-03/archive.json) · [04 보관](trial-04/archive.json) · [05 보관](trial-05/archive.json) · [06 보관](trial-06/archive.json)
