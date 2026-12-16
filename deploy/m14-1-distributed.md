# M14-1 · Host와 Orin NX의 20km/h 직선 주행

[실측 결과와 원본 해시](m14-1-distributed.json) · [Host 단독 주행](m14-1-straight20.md) · [분산 실행 구성](m13-functional-sil.md)

**분산 기능 SIL을 통과했다.** 시드 11에서 CARLA 45초를 진행하는 동안 물리 구간 4,500개를 모두 정산했다. 실시간으로는 1초에 시뮬레이션이 약 0.063초 진행됐다. 실시간 주행의 시간 조건은 충족하지 못했다.

## 주행 결과

Host는 Town06_Opt S01의 물리, 카메라와 EV 정산을 맡았다. Orin NX에서 영상 검출, 위치 추정, Classical 계획과 제어, 전후방 존과 하위 ECU를 실행했다. 양쪽 모두 같은 721개 노선 지점, 20Hz GNSS, 20km/h 설정과 모델을 요구한다.

| 측정 항목 | 결과 |
| --- | ---: |
| 정속 10초, 200개 차체 표본의 최대 오차 | 0.0462km/h |
| 횡오차와 방향 오차 p95 | 0.0530m, 0.470° |
| 정상 정차 요청 시 속도 | 19.977km/h |
| 원래 정차 요청부터 제동압 45kPa까지 | 68.0ms |
| 정차 요청부터 물리 정지까지 | 5.768초, 16.137m |
| 보호 전환, 정상 제동 인계, 고전압 차단 | 0회, 확인, 확인 |

RGB·Depth 원본 450쌍의 해시가 일치했다. ARM64에서 계획 승인 686건을 재현했다. 같은 입력을 x86-64와 비교했을 때 거부 여부가 달라진 사례는 없었고 궤적 성분의 최대 절대 차이는 5.87×10⁻¹⁴ 미만이었다. Host의 물리 구간과 EV 영수증을 전수 대조했다. SocketCAN 42,181건과 SOME/IP 104,497건의 전달 시간을 집계했다. 서버, Host Plant, NX, 기록 회수의 종료 코드는 모두 0이었다. NX 보관본과 원장 복사본을 원본과 대조해 차이 0건을 확인했다.

## 서로 다른 두 시간 기준

시뮬레이션 시각으로는 [원래 촬영과 세 역할의 명령을 연결한](m14-1-timing.md) 물리 구간이 2,834개였다. 촬영부터 전달, 계획, 제어, 물리 적용 시작까지 각 단계의 p95는 40.0, 52.0, 40.0, 18.0ms였다. 같은 표본에서 직접 계산한 촬영부터 적용 시작까지의 p95는 150ms였다.

동기 시험은 한 단계의 처리가 끝날 때까지 물리 시계가 기다린다. 아래 값은 각 장치의 단조 시계로 측정했다. 두 장치의 시각을 직접 빼지 않았고, 각 구간은 서로 포함되거나 겹칠 수 있다.

| 측정 구간 | p95 |
| --- | ---: |
| Host 영상 쌍 준비부터 검출 결과 수신까지 | 660.95ms |
| Host 압축 두 장 합계 | 61.87ms |
| Host 요청 준비 후 전송과 응답 대기 | 572.44ms |
| NX 수신 후 복원·검증 | 107.62ms |
| NX 전처리 / 모델 실행 / 후처리 | 18.18 / 221.96 / 1.55ms |
| NX 검증 후 결과 생성까지 중 위 세 단계 외의 시간 | 126.41ms |
| Host 제어 교환 / 물리 진행 요청부터 영수증까지 | 99.59 / 28.35ms |

## 검출 결과 전달 비용 줄이기

[기존 추론 함수](m12_1b_perception.py)는 오프라인 비교를 위해 RGB와 모델 입력의 해시를 만들고 모델의 전체 출력을 리스트로 복사한다. [분산 카메라](m12_2/vision.py)는 검증된 검출 상자만 전송한다. 원본 BGRA와 깊이의 양쪽 해시 검사를 보존하고, 추론 뒤 비교용 복사를 별도 경로로 분리했다.

변경 후 NX에서 같은 카메라 원본 24장을 두 함수에 한 번씩 넣었다. 단독, 정지 차량, 보행자, 앞차 감속에서 각 6장을 선택하고 먼저 실행하는 함수를 번갈아 바꿨다. 검출 18개를 포함한 24개 응답 모두 직렬화 결과가 일치했다. 함수 실행 시간 p50은 310.69→212.48ms, p95는 316.42→222.53ms였다. 추론을 제외한 반환 준비 시간 p95는 103.11→0.04ms로 줄었다. 이 비교에는 네트워크와 차량 제어가 포함되지 않는다. 위의 분산 주행은 최적화를 적용하기 전 측정값이다.

전체 해상도의 모델 실행만으로도 200ms 장면 수명을 넘는 표본이 있다. 기존 실시간 계획 경로는 [저속 상한 0.5m/s](m12_2r/active_plan.hpp)를 사용한다. 고속 실시간 검증에는 작은 영상에서의 관측 거리, 가속 추론의 검출 동등성, 물리 주기와 명령 만료를 함께 확인해야 한다.

## 재현

[기능 SIL 준비](m13-functional-sil.md)에 따라 두 장치에 같은 소스를 빌드한다. Host의 빈 결과 경로와 사용하지 않는 기본 포트를 지정한다. 별도 시험 모듈 없이 실행한다.

```bash
export STRATADRIVE_M12_STREAM_PLANT=1 STRATADRIVE_M12_LIVE_CAN=1
export STRATADRIVE_M12_LIVE_SOMEIP=1 STRATADRIVE_M12_HOST_EVIDENCE=1
export STRATADRIVE_M12_PLANNER=classical STRATADRIVE_M12_FUNCTIONAL_GNSS_HZ=20
bash deploy/m12_2/run_distributed.sh "$SSH_ALIAS" "$NX_ROOT" "$RUN" s01-20 11 "$PORT"
i=tests/integration/carla
export PYTHONPATH="$PWD:$i:$PWD/tests/integration/perception"
M12_AUDIT_HOST="$SSH_ALIAS" M12_AUDIT_ROOT="$NX_ROOT" \
  python3 "$i/audit_m11_classical.py" "$RUN/trial" --output "$RUN/audit" \
  --native-replay "$PWD/deploy/m12_2/replay_arm64.sh"
python3 "$i/audit_m7_1r_work.py" "$RUN/trial" --output "$RUN/solver-audit.json"
python3 deploy/m12_2/audit_stream.py "$RUN" --socketcan "$RUN/nx/socketcan.csv" --someip-dir "$RUN/nx"
python3 "$i/audit_m14_timing.py" "$RUN"
```
