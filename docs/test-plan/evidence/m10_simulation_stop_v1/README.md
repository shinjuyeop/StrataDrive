# M10 simulation-time 보행자 정상 정지

프로젝트 책임자는 Trial 27의 `67f31f59`를 기준으로 M10 기능 수용과 wall-clock 실시간 통합을 분리했다. 기능 시험은 M7의 동기 CARLA 실행과 M8의 NormalStop·StopLease·전원 차단을 사용한다. [ADR-0128](../../../archive/design-decisions.md#adr-0128) · [M7 기능 통합](../m7_carla_integrated/simulation-time/README.md) · [M8 저속 정지](../m8_stop/README.md)

## 판정

**M10 CLOSED — Simulation-time Functional Integration.** 2026-12-01, 동일 프로파일로 새 CARLA episode 두 개를 실행하고 원본 영상·수신·CAN/Actual·solver/EV·정차 인계를 독립 감사했다. 두 실행 모두 보호 구간 0개, 원본 BMS Off, 세 접촉기 open, HV bus 27V 및 `Complete`를 확인했다. 정차 이후 원래 권한으로 정차를 유지했다. [실행 12 감사](attempt-12/audit.json) · [실행 13 감사](attempt-13/audit.json)

| 실측 항목 | 실행 12 | 실행 13 |
| --- | ---: | ---: |
| 실제 2K RGB / 물리 / EV 정산 | 90 / 900 / 900 | 90 / 900 / 900 |
| 최초 수용 차체 속도 / 변위 | 0.535m/s / 0.548m | 0.535m/s / 0.548m |
| 정지 요청 / 사용한 원본 영상 | 312 / 63 | 312 / 63 |
| 최초 요청 → 정상 제동 압력 45kPa | 68.000ms | 68.000ms |
| 최초 영상 만료 → 새 영상의 정상 압력 495kPa | 10.000ms | 10.000ms |
| 최초 요청 → 물리 정차 | 728.000ms | 728.000ms |
| 원본 100kPa 유지 관측의 정차 확인 자료 구간 | 80.000ms | 80.000ms |
| 최초 요청 → 인계 / Complete | 910.4ms / 1,518.0ms | 910.4ms / 1,518.0ms |
| 정상 인계 후 물리 유지 구간 | 532 | 532 |

표의 시간은 모두 simulation time이다. 정상 구동 토크가 감소하고 0Nm에 도달했으며 마지막 1초 pose drift는 1mm 이하였다. 기존 60ms 확인 조건을 충족한 원본 획득값을 별도 감사에서 80ms 구간에 걸쳐 확인했다. [실행 12 CAN/solver/EV](attempt-12/work.json) · [실행 13 CAN/solver/EV](attempt-13/work.json)

벽시계에서 서버 시작·시험·소유 프로세스 종료까지 각각 74.622초와 73.674초가 걸렸다. 대기와 첫 호출을 포함한 영상 콜백→추론 완료의 실제 최댓값은 각각 589.307ms와 596.255ms였다. 기능 수용 기한은 simulation clock으로 계산하며, 이 벽시계 수치는 기능 실행을 설명하는 측정값이다. [실행 12 서버](attempt-12/server.json) · [실행 13 서버](attempt-13/server.json)

## 중간 실패와 원본

시작 제한, 독점 소유 전 센서 배치, 인지 INIT, 초기 영상 간격, Power 허가, StopLease 전송 및 갱신의 실패를 기록했다. 실행 10은 물리 900구간과 Complete를 기록했으나 이전 M7 시나리오에 맞춘 정상 주행 구간 수 검사에서 실패했다. 기능 fixture에는 실제 정상 주행과 정상 인계 이후 유지 구간을 각각 검사하고 두 번 다시 실행했다. 중간 실패는 기능 수용 횟수에 포함하지 않는다. [중간 실패](attempts.json)

90장씩의 원본 BGRA·물리 trace·실행 로그와 실패 원본은 호스트 증거 볼륨에 보존했다. 원본 경로·파일 크기·SHA-256 및 두 실행의 프로파일·producer 동일성을 기록했다. 두 실행의 전체 원본 영상을 복원해 trace의 SHA-256과 대조했다. 영향 범위 CTest 65개와 Python 4개가 통과했다. [원본 매니페스트](artifacts.json) · [CTest](ctest.log) · [Python](perception-python.log)

## 시험 조건과 판정 기준

- Town03_Opt · ClearNoon · 첫 번째 spawn 지점 · 가상 EV V1/NoDrive 320 solver substep. M8 SpeedPI로 실제 저속 주행하며 고정 위치의 CARLA 보행자를 ego에 장착한 2560×1536 RGB 센서가 관측한다.
- 물리 10ms, 센서 실제 10 frame 간격, 제어 20ms. UE의 float 비교에서 초기 11 frame 간격을 피하도록 이 프로파일의 센서 옵션을 0.099999초로 지정한다. CARLA에서 받은 영상의 원래 frame과 elapsed timestamp를 같은 episode의 물리 스냅샷에 대조한다. 결과는 촬영 4개 물리 프레임 뒤 관측 시점에서만 다음 제어에 공급한다. 추론과 저장은 이 배리어에서 수행한다. 실제 CARLA는 owner가 다음 physics ticket을 승인할 때 진행한다.
- 기존 D-FINE-M 960 CUDA 후보의 등록 해시에 묶인 출력만 2K typed 수신기로 보낸다. 200ms 장면 수명은 원본 simulation clock에 고정한다. 수신 시각·추론 완료는 실제 wall-clock으로 기록한다. 동일 영상에서 정지 요청을 갱신할 수 있는 시한은 원래 영상 만료까지다.
- NormalStop의 요청 나이·수명, CAN/P05/Actual, 8-role 권한, 배분, work 정산과 보호 계약을 적용한다. 최초 요청 전 차체 속도 ≥0.5m/s, 변위 ≥0.20m, 평균 후륜 >1.5rad/s를 검증한다. 실제 정상 제동 압력 상승·구동 토크 감소, 최초 장면의 만료 뒤 새 장면에 연결된 정상 압력, 물리 정차, 최소 60ms 정차 확인, 세 actuator의 StopLease·ACK, 원본 BMS Off와 Complete, 마지막 1초 정차 유지를 같은 조건으로 두 차례 요구한다. [프로파일](../../../../profiles/m10-functional-stop-sim-v1.json) · [독립 감사](../../../../tests/integration/carla/audit_m10_simulation_stop.py)

## 실시간 결과의 범위

**M10 Wall-clock Real-time Integration — Partial / OPEN, deferred to M12.** 기존 200ms 장면 프로파일과 100ms 처리 목표, 6개 클래스 품질, 30초·5분 실행, 영상 기반 정상 요청·물리 압력 상승과 토크 감소, Trial 21의 최초 원본 만료 이후 정상 제동, 입력 상실 보호 정차 및 같은 차량의 새 세션 재가입 결과를 보존한다. 실시간 정상 정차·인계·HV-off·Complete와 동일 조건 재현의 미달은 M12에서 관리한다. [Trial 01–27](../m10_stop_closeout_v1/README.md) · [품질](../m10_quality_pipeline_v4/README.md) · [5분](../m10_service_half_v1/README.md) · [보호와 재가입](../m10_source_witness_v1/README.md)

## 재현

기존 CARLA source/SDK, CUDA 환경, 모델을 사용한다. 같은 조건의 두 번 실행에는 서로 다른 새 runtime과 output 경로를 지정한다. 모델과 manifest는 [기존 2K 후보의 자산](../m10_async_native_v1/README.md#회귀와-재현)이다.

```sh
root="$PWD"
tools=/d/shin/stratadrive-tools
run="$root/build/m10-simulation-new-run"
cmake --build build/m7-functional --target m7_wheel_shadow
export VK_ICD_FILENAMES=/usr/share/vulkan/icd.d/nvidia_icd.json
export PYTHONPATH="$root:$root/tests/integration/perception"
python3 tests/integration/carla/m7_1o_run.py \
  --engine "$tools/UnrealEngine_4.26" \
  --source "$tools/m7-source/carla-0.9.16" \
  --python "$root/build/m10-perception/cuda-venv/bin/python" \
  --fixture "$tools/m7-source/m7-1m-fixture" \
  --runtime "$run/runtime" --output "$run/trial" \
  --native-actual "$root/build/m7-functional/tests/integration/carla/m7_1g/m7_wheel_shadow" \
  --startup-seconds 600 --vehicle-substeps 320 --solver-work --held-steer-sleep \
  --simulation-continuous --speed-loop --cameras --ticks 900 \
  --m10-functional-camera profiles/m10-functional-stop-sim-v1.json \
    build/m10-resolution-v2/models/dfine-960.onnx build/m10-resolution-v2/models.json
python3 tests/integration/carla/audit_m10_simulation_stop.py "$run/trial" --output "$run/audit.json"
python3 tests/integration/carla/audit_m7_1r_work.py "$run/trial" --output "$run/work.json"
```
