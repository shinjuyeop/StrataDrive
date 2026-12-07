# M12-4 연속 카메라·NX 통합 및 저속 Runtime 검증

2026-12-07, 기준 `5f22f805`, 구현 `c72f6341`, 원천 대조·소비 시점 감사 `96cf2a13`. 실제 CARLA RGB·Depth를 49초 동안 Orin NX에서 처리하고, 원래 Drive 입력 거부를 재구성했다. 고정한 최종 후보에서 비영상 직선·곡선과 AI 직선·곡선 모두 첫 회차에서 실패했다. 30초 정상 주행과 연속 AI 공급을 함께 만족한 회차는 0개다. 모든 회차의 실행물·원본 식별자·측정 분포는 [회차별 결과 JSON](m12-4-continuous-ai.json)에 있다.

## Drive가 처음 거부한 입력

원래 곡선 04·05에서 휠과 HV 메시지는 모두 존재했다. 휠 source, 휠 dependency, HV source의 나이는 각각 세 값 모두 16.577ms와 16.425ms였다. 휠–HV skew는 두 번 모두 0이었다. Drive가 가진 HV dependency만 원래 30ms 상한을 넘었다. 최초 거부 시각은 NX 단조 시계, 물리 취득은 Host 단조 시계로 비교했다. 두 장비의 원시 시각을 직접 빼지 않았다.

| 곡선 회차 | 거부 당시 보유 프레임 | HV dependency 나이 | 다음 프레임의 NX Plant 수신 | 가장 오래된 원천 |
|---|---:|---:|---:|---|
| 04, Nano 64쌍 | 1298 | 30.125075ms | 거부 뒤 2.402612ms | 1297번 휠, 적용된 proof의 원본과 동일 |
| 05, Nano 64쌍 | 1844 | 30.086186ms | 거부 뒤 3.334868ms | 1843번 휠, 적용된 proof의 원본과 동일 |
| 최종 Nano, 연속 | 714 | 30.136819ms | 거부 뒤 3.698720ms | 713번 휠, 적용된 proof의 원본과 동일 |

Host 물리 WAL의 이전 프레임 취득 시각이 EV 정산의 interval-begin wheel과 일치한다. EV는 적용된 actuator proof의 원본, 이 휠, coil 원천 중 가장 오래된 dependency를 전달한다. NX Plant의 bounded-clock 변환 결과가 Drive의 first-fault snapshot에 보존된 HV dependency와 일치했다. Power·BMS가 같은 전기 상태를 처리해도 이 원천은 갱신되지 않는다. 04에서는 마지막 AI 소비로부터 4.598초 뒤 보호가 동작했고, 비영상에서도 같은 30ms 거부가 나왔다. AI 부하 단독 원인이라는 증거는 없다.

먼저 spectator viewport만 320×180으로 줄이고 실제 센서 해상도를 유지했다. 카메라 전용 곡선에서도 HV dependency가 30.022ms에 도달했다. 다음으로 물리 취득과 shared receipt 발행 사이에서 320개 rear shaft mean을 중복 JSON 직렬화하는 부분을 줄였다. 선택 설정 `STRATADRIVE_M12_REFERENCE_SOLVER_MEANS=1`은 원래 ABI 2 binary solver 기록을 같은 frame·ticket으로 참조하고 export 때 값을 복원한다. WAL과 solver 검사는 원래 분해능으로 수행한다. 이 변경 한 가지를 고정한 후 아래 비교를 수행했다. 이 후보로 공급 문제를 해결하지 못했다.

최종 비영상 정차 후에는 원천이 달랐다. 직선 4870번과 곡선 4192번에서 제한 원천은 각각 4868번·4190번의 **적용된 proof 원본**이었다. 바로 전 프레임의 휠과 coil은 더 새로웠다. 따라서 다음 수정에서 물리 취득 주기만 줄여도 두 경계가 함께 해결된다고 볼 수 없다. AI 곡선은 714→715번 Host 물리 취득 간격이 21.437ms였다. 움직이는 구간은 이 프레임 간격을, 정차 후에는 최종 정산까지 선택하는 proof의 원천을 따로 추적할 수 있다.

### 30/50ms 검토

이번 실측은 HV dependency 예산이 실제 거부 경계임을 보여 준다. 30/50ms 후보는 휠·HV source 30ms와 skew 20ms를 유지하고 **HV dependency만** 최대 20ms 더 허용한다. 그 시간에 등속으로 이동하는 거리는 0.5m/s에서 10mm, 2m/s에서 40mm다. 이는 제동거리 보증이 아니다. 고장 주입에서는 wheel·HV·coil을 각각 동결하고 30/50ms 경계 직전·동일·직후, 명령 expiry, 양의 torque 차단, 제동 시작, 정지거리, 정차 후 HV-off와 EndAck를 비교해야 한다. 특히 같은 proof를 계속 발행할 때 만료가 연장되는지 확인해야 한다. 이번 실행의 두 age 상한은 모두 30ms였다. [기존 요구사항 검토](m12-review.md)

## 카메라 조건별 실제 주행

모두 0.5m/s, 10ms 물리 4,900프레임, 목표 대역 ±0.05m/s, plateau 30초, Runtime 기록이다. 영상 회차에서는 960×576, 수평 시야각 90°, RGB·Depth 10Hz를 사용했다. 추론 회차는 C2 RGB / C1 Depth와 NX CUDA ORT Nano640을 사용했다. 일반 렌더 스레드, grow-targets, 제어 bind 전 렌더 warmup 150 tick을 썼다. NX는 봉인된 실영상 한 장으로 12회 추론한 뒤 수신 준비를 알렸다. 비영상은 기존 렌더 없는 조건이다. 2ms release·4ms watchdog과 명령 expiry를 유지했고, 새 권한이나 커널 설정은 적용하지 않았다.

| 최종 조건 | 정상 물리 프레임 | 목표 대역 | 격자 누락 | 첫 확인 경계와 종료 결과 |
|---|---:|---:|---:|---|
| 곡선, 비영상 | 3,428 | 30.170초 | 0 | 정상 정차 1.857초 후 Drive HV dependency 30.013755ms. EndAck 실패 |
| 곡선, 카메라만 | 1,319 | 10.141초 | 2 | NX Front가 local protection을 먼저 기록. Steering·Brake는 upstream protection, 이후 Rear 전파. Front를 먼저 보호시킨 세부 입력은 미확정 |
| 곡선, 카메라+NX metric | 431 | 1.260초 | 1 | Drive HV dependency 30.136819ms. 정상 노출 43쌍 |
| 직선, 비영상 | 3,429 | 30.170초 | 0 | 정상 정차 1.876초 후 Drive HV dependency 30.107043ms. EndAck 실패 |
| 직선, 카메라+NX metric | 0 | 0초 | 9 | arm 전 Drive HV dependency 30.006028ms. 정상 노출 0쌍 |

각 인수 조건에서 실패한 첫 회차를 분모에 포함했다. **직선·곡선 각각 비영상 0/1, AI 0/1**이고 2·3회차는 실행하지 않았다. 최종 비영상은 양쪽 모두 HV-off와 속도·경로 부분 기준을 통과했다. 직선/곡선의 횡오차 p95는 6.64/2.96mm, 방향 오차 p95는 0.086/0.090°, 과속은 4.93/4.92%였다. CARLA는 정상 종료했지만 네 인수 회차 모두 NX 종료 코드 1이어서 공동 종료 실패다. 직선 AI 회차는 arm 이전 보호로 일부 통합 감사가 비어 있어, 속도·종료 판정에 별도로 원래 물리 기록과 NX 종료 상태를 썼다. 최종 다섯 회차의 4,900프레임 WAL 감사에서 만료된 물리 적용은 각각 0건이었다. 실제 torque·조향·제동, 실행 감시 범위, 정차·평가 불가능 항목은 JSON의 `integrated`, `route`, `stop`, `outcomes`, `first_watch_faults`에 기록했다.

비교 이전에는 같은 경로의 카메라 전용 04가 정상 곡선 30.170초와 EndAck를 통과했고, 이번 비영상 직선 기준 회차도 30.170초와 최종 4,900건 EndAck를 통과했다. 둘 다 최종 후보의 3회 집계에는 포함하지 않았다. 최초 연속 파일럿은 490쌍, 100ms 이내 484쌍이었으나 정상 주행 0프레임이었다. 이 회차에서는 NX Brake watchdog이 Plant보다 약 21µs 먼저 기록되었고 Front도 뒤따랐다. 이때 NX 파일 조회가 겹쳤으므로 부하 원인을 단정할 수 없다. 작은 spectator를 적용한 수정 전 곡선 metric 회차는 490쌍 중 NX·Host 유효 449쌍, 정상 노출 5쌍이었다. [이전 카메라 회차](m12-4-stationary-shadow.md)

## 연속 처리 성능

예정 수는 전체 물리 프레임과 최초 카메라의 10프레임 위상으로 계산했다. 최종 AI 두 회차 모두 **예정 490, RGB 490, Depth 490, 일치·전송·복원·추론·소비 490쌍**이다. drop·미완성 쌍은 0, 큐 최고 수위는 1/2, 영상 원본 저장은 0이었다. NX의 scene 유효기간은 원래 노출 source 기준으로 검사한다. 소비 시점에는 같은 회차 WAL에서 그때까지 완료된 마지막 물리 프레임으로 source 만료를 다시 대조했다. Host 소비에서는 실제 물리 취득 완료 시각을 다시 확인한다.

| 49초 물리 구간 측정 | AI 곡선 | AI 직선 |
|---|---:|---:|
| 물리 취득 완료→Host 소비 p50 / p95 / p99 / 최대, ms | 94.69 / 99.11 / 111.40 / 112.13 | 103.21 / 108.56 / 115.35 / 121.00 |
| 물리 취득 후 100ms 안에 소비 | 474/490 (96.7%) | 34/490 (6.9%) |
| 물리 취득 후 200ms 이전 소비 | 490/490 | 490/490 |
| NX pose·metric 수용 및 Host 소비 시점에도 원래 source 유효기간 충족 | 425/490 (86.7%) | 478/490 (97.6%) |
| NX 검사와 Host 100ms가 모두 유효 | 415/490 (84.7%) | 26/490 (5.3%) |
| 유효 소비 사이 최대 간격 | 300.42ms | 10,010.11ms |
| 유효 장면이 연속 공급된 정상 속도 대역 | 0초 | 0초 |

곡선/직선에서 물리 취득→두 번째 센서 콜백 p50은 9.14/16.92ms였다. NX 모델 실행 자체의 p95는 34.91/34.94ms로 비슷했다. 모델 시간 하나로 이 차이를 설명할 수 없다. 곡선 p95는 두 평면 압축 시간 합 11.38ms, Host socket send 0.30ms, NX 수신·복원 21.09ms, RGB/Depth 개별 복원 10.40/4.25ms, 전후처리 포함 모델 42.84ms, NX metric 6.93ms였다. 개별 복원·전송 측정 구간이 일부 겹치므로 합산해 종단 지연을 산출하지 않았다.

NX 단조 시각으로 실제 수신 구간과 겹치는 500ms tegrastats 표본은 곡선 97개, 직선 96개였다. 곡선/직선 최고 GPU 98/98%, 온라인 CPU 평균의 최고 47.4/32.4%, RAM 2,453/2,498MB, junction 59.56/60.00°C, 보드 입력 12.58/10.64W였다. 보호 이후 표본을 포함한다. 정상 30초 부하에 대한 열·전력 상한은 아직 측정하지 못했다. 프로세스별 CPU/RSS와 단계별 분포는 JSON에 포함했다.

## 실제 NX에서 연결한 범위

- **실시간 wall 회차.** 실제 카메라, 원본 SHA 확인, Nano 추론, NX의 기존 M11 Localization 및 Metric World Model을 연결했다. GNSS·IMU, 물리 receipt의 양쪽 rear wheel, epoch·ego·sensor ID, 노출 시각과 capture pose history를 사용했다. 기존 2K Reference와 구분되는 960×576 등록 프로파일의 초점은 480px, 주점은 (480, 288), calibration revision은 2다. 기존 corridor·track·좌표 변환을 사용했고 누락·만료·다른 원천은 거부했다. GT는 별도의 채점 로그에만 기록했다. 독립 누락 probe에서도 NX가 tracks 0, unavailable로 응답했다.
- **같은 원천으로 연결한 NX 기능 검증.** F04 원본의 500구간에서 동일 Reference 입력에 대한 실제 분산 replay 결과가 500/500 일치했다. Localization 500, Classical 56, Learned 56, PlanSupervisor 278, 정산 499건이었다. 같은 F04의 실제 RGB·Depth를 960으로 축소하고 원본 해시·epoch·프레임·센서 시각을 보존해 별도로 Nano 추론을 수행했다. packed depth에는 최근접 보간을 사용했다. NX에서 50노출 중 38건을 metric이 수용했고, **실제 force와 EKF capture pose가 연결된 Classical 56회, Learned 56회, 그중 warmup 11회·모델/게이트 수용 45회**를 기록했다. 기존 PlanSupervisor의 shadow 선택은 Classical 13회, Learned 43회였다. 출력은 차량으로 보내지 않았다.
- **남은 경계.** wall 회차에는 F04처럼 M11 계획 release와 같은 시계·epoch로 발행되는 `AvailableForce`와 현재 pose의 소비 인터페이스가 없다. 실시간 연결은 NX Metric World Model까지, 두 planner와 supervisor까지의 연결은 NX 고정입력 기능 검증까지 확인했다. F04의 기능 결과를 wall 정상 30초나 실제 제어 권한으로 집계하지 않았다.

## 운영 모델 판단

독립 M10의 11개 사이트 891장은 원본 RGB SHA·scene·frame과 평가 전용 GT를 일치시켜 채점했다. Nano640·Small640·중앙 확대는 이 입력 전체를 이번에 NX에서 계산했다. Reference는 기존 2K M960 결과를 사용했다. 고정 위치 차량 64쌍 비교에서는 네 후보 모두 같은 native 960×576 픽셀을 입력받았다. 표의 시간은 해당 64쌍에서 전후처리를 포함한 NX 모델 시간이다. 검증된 ACK까지의 시간은 Host에서 압축을 시작한 시점부터 측정했다.

| 후보 | 독립 precision / recall | 보행자 recall | far 표적 recall | 고정 원거리 차량 검출 / 최장 연속 미검출 | 모델 / ACK p95, ms |
|---|---:|---:|---:|---:|---:|
| Nano640 | 76.2 / 58.1% | 29.2% | 38.4% | 45/64 · 16장 | 42.76 / 103.88 |
| Small640 | 80.6 / 67.1% | 44.6% | 43.4% | 16/64 · 48장 | 73.05 / 101.56 |
| Reference M960 | 85.0 / 82.2% | 67.1% | 76.8% | 11/64 · 13장 | 195.41 / 226.89 |
| Nano640 전체+중앙 확대 | 78.3 / 77.4% | 58.0% | 66.7% | 62/64 · 2장 | 100.37 / 128.69 |

근거리 고정 차량은 모두 64/64였다. 매칭된 예측의 중심 depth와 GT 박스 전면 간 절대 축거리 오차 p95는 근거리 0.255–0.261m, 원거리 0.219–0.222m였다. 이는 해당 차량의 중심 픽셀/표면 비교다. 보행자 거리 오차, 주행 중 전 클래스의 깊이 정확도 및 시간적 미검출 길이는 이 자료로 산출할 수 없다. JSON에는 독립 near·medium·far 구간의 TP/FP/FN·precision·recall과 클래스별 지표, native actor별 연속 미검출을 담았다.

운영 모델 승인은 보류한다. 중앙 확대는 보행자와 원거리 recall을 개선했으나 두 번의 추론만으로 p95 100ms를 썼다. M12-5에서는 먼저 단일 pass/선택적 ROI의 두 회차를 같은 장면·같은 종단 지표로 비교하고, TensorRT의 기존 엔진 빌드 실패·혼합 정밀도 동등성 실패 경계를 확인한 연산자만 프로파일링한다. FP16 후보는 같은 891장, 가까운 보행자·원거리 연속 장면, 추적 및 종단 유효기간을 함께 통과해야 한다. [기존 모델 및 TensorRT 실측](m12-1c-orin-nx.md)

## 재현과 회귀

Host 원본은 `/e/stratadrive-m12-4`에 있고 `continuous` 하위에 기능·품질 결과와 NX 자원 로그가 있다. 영상 저장 기본값은 비활성이다. SSD에는 비동기 SQLite WAL을 두었고, wire와 엔진 spool은 별도 HDD에 두었다. 최종 AI 곡선 WAL 디렉터리는 72MiB였다. 시험 후 루트 SSD 여유는 56GiB였다. 원본을 대조할 수 있게 유지했다.

검증된 Host Plant SHA는 `dcb2fb62954e6f34cd630c4f58d64186ef1108221fb420d9f60c9400a55a202d`, NX ECU는 `79bd6a7da91349aa635fadab0a7b10a8c3954729abf81d58c2fe0cd3b057bdb1`이다. 실시간 metric ELF는 `d44ecfb35bffd4fe5d89713cbf15cabc064224fc3f14a2303856f68aefeb1dfa`, PLAN 기능을 추가한 F04 ELF는 `618060bc41f3b5471e73a54bd51931abe92ff835e6f609396b4a66127493548d`이다. 각 회차에 배포한 Python 파일 및 모델·resize·GRU 해시는 JSON에 있다. 실시간 시험 뒤 missing-receipt 처리와 감사 출력도 보완했으며, 이 경로는 별도 NX 누락 입력으로 검증했다.

벤치 환경과 보관 원본에서 다음과 같이 결과를 재계산한다.

```bash
ROOT=/e/stratadrive-m12-4
B="$ROOT/continuous"
RUN="$ROOT/m124-supply-curve-metric-1"
python3 deploy/m12_2r/audit_drive_input.py "$ROOT/m124-camera-runtime-curve-infer-04"
python3 deploy/m12_2r/audit_drive_input.py "$RUN"
python3 deploy/m12_2r/continuous_performance.py "$RUN" "$B"/board/stats-*.jsonl
python3 deploy/m12_2r/audit_wall.py "$RUN/trial"
python3 deploy/m12_2r/runtime_verdict.py "$RUN" --profile runtime --ticks 4900 \
  --plateau-ms 30000 --route-audit "$RUN/route-audit.json"
PYTHONPATH=.:deploy:tools:tests/integration/perception build/m10-perception/cuda-venv/bin/python \
  deploy/m12_1b_quality.py score build/m12-1c-host/A6-N-host-quality.json "$B/zoom.json" /tmp/m124-zoom-score.json
```

wall 재현은 아래 순서다. Host에서 `build/m12-2-host/local.env`를 로드한다. 실제 실행에 쓴 `$ROOT/<회차>.env`에는 route·물리 horizon·우선순위·기록 매체가 있다. 카메라 JSON은 같은 벤치의 `$B/capture.json`, `$B/infer-metric.json`이다. 후자의 필수 설정은 `"mode":"infer", "frames":"run", "nx_metric":true, "retain_pairs":false`다. NX에 이 구현의 transport·metric Python 모듈과 ARM64 `m11_metric_replay`를 배치한다. 기존 NX 수신 명령에 아래 옵션을 쓰고 `ready`를 확인한 후 새 label로 실행한다.

```bash
# NX, 기존 배포 경로를 가리키는 셸 변수 사용
PYTHONPATH="$SRC:$SRC/deploy" "$NX_PY" "$SRC/deploy/m12_1b_transport.py" receive \
  "$NX_ZSTD" "$NX_IP" "$HOST_IP" 55436 --width 960 --height 576 --candidate-size 640 \
  --model "$NANO" --model-sha256 ae8e94afe206a7323a9472a4d0be2fe4adf4b3c70e04d99d5dd3bab286c2a863 \
  --resize "$NX_RESIZE" --resize-sha256 c794c51f3a997605081c8faef38220ed5bbc124fc45c41a703fe29f534dd1a81 \
  --warmup-samples "$SMOKE_IMAGES" --shadow-detections --accept-timeout 170 --metric-executable "$NX_METRIC"

# Host, 원래 모듈이 복원된 상태에서 시작
source build/m12-2-host/local.env
set -a
source "$ROOT/m124-supply-curve-metric-1.env"
set +a
export M12_REMOTE_PLANT="$ROOT/reservation-host/m12_remote_wall_plant"
module=(python3 tools/carla/m7_nodrive/build_endurance.py --engine "$CARLA_ENGINE" \
        --source "$CARLA_SOURCE" --output "$B/module")
( set -e
  "${module[@]}" --install
  trap '"${module[@]}" --restore' EXIT
  bash deploy/m12_2r/run_integrated.sh orin stratadrive/m12-2r-164048f5 "$ROOT/$NEW_LABEL" "$NEW_LABEL"
)
```

비영상·카메라 전용은 각 회차의 환경 파일을 새 셸에 로드하고 NX 영상 수신기를 생략한다. 제한된 F04 기능 비교에는 해당 실행의 `archive-diagnostics.jsonl`와 봉인된 trial이 필요하다. 다음 명령은 서로 다른 회차의 force를 섞지 않고 기존 분산 경로·planner를 사용한다.

```bash
source build/m12-2-host/local.env
TRIAL="$PWD/build/m12-2-host/f04-11/trial"
STRATADRIVE_M12_ARCHIVE="$TRIAL" STRATADRIVE_M12_REPLAY_INTERVALS=500 \
  STRATADRIVE_M12_REPLAY_DIAGNOSTIC=1 bash deploy/m12_2/run_distributed.sh \
  orin stratadrive/m12-2-60eeddcc "$NEW_REFERENCE_OUTPUT" f04 11 56100
PYTHONPATH=tests/integration/carla build/m10-perception/cuda-venv/bin/python \
  deploy/m12_2r/nano_planner_replay.py stage "$TRIAL" "$NEW_REFERENCE_OUTPUT/archive-diagnostics.jsonl" "$NEW_INPUT"
# NX에서 위 입력 디렉터리와 route.txt를 사용한다.
PYTHONPATH="$SRC:$SRC/deploy:$SRC/tests/integration/carla" "$NX_PY" \
  "$SRC/deploy/m12_2r/nano_planner_replay.py" run "$NX_INPUT" "$NANO" "$NX_RESIZE" \
  "$NX_METRIC_WITH_PLAN" "$M11_CLASSICAL_REPLAY" "$LEARNED_MANIFEST" "$NEW_OUTPUT_JSON"
```

최종 빌드에서 native **1,718/1,718**, M4 **17/17**, wire **4/4**, WAL **6/6**, bounded clock **8/8**, shadow 입력 **3/3**을 통과했다. 추가된 native 시험은 모델·캘리브레이션·depth layout 교차 입력을 거부하는지 확인한다. 초기 변경 전 병렬 회귀 한 번에서 Drive의 blocked-owner watchdog 시간 시험이 실패했고, 변경 전 전체 직렬 1,717건과 최종 전체 직렬 시험이 통과했다. 이번 장비 회차에서는 자연 발생 보호를 관측했고, watchdog·만료 회귀는 위 시험으로 확인했다. CARLA 후보 SHA는 `309398ef91f7fb372857a05864cfb67e6a6f9f1a29e7f374883a536f1cc18d3e`였다. 각 시험 종료 시 복원했고, 마지막에 설치된 원본의 SHA-256 `099f15274e768049c774166b17eb55838e672f9098f7d9e9f89aeddab6f81134`를 별도로 읽어 확인했다.

## M12-5 진입에 남은 작업

1. 주행 중에는 긴 Host 물리 간격에서 다음 wheel/EV sample을 언제 발행할 수 있는지, 정차 후에는 두 프레임 전 proof를 선택한 release가 언제 바뀔 수 있는지 측정한다. 보호 재현에서 양쪽 원천이 각각 개선됐을 때 최종 조건을 다시 고정한다.
2. NX Central에서 같은 세션의 `AvailableForce`, planner release, 해당 release의 EKF pose를 읽기 전용으로 전달한다. live wall에서도 stale/future/다른 epoch/누락 force 시 후보 폐쇄와 supervisor 선택을 기록하고 운전자 제어·CAN 경로를 분리한 상태로 확인한다.
3. 정상 속도 대역에서 30초 전체 유효 장면 공급과 직선·곡선 3/3을 비영상·AI 각각 검증한다. 카메라 콜백 지연, 유효 장면의 최대 공백, 안전 정차·HV-off·마지막 EndAck·실제 종료를 공통 인수 조건으로 사용한다. 모델의 보행자·거리별 품질과 종단 지연까지 충족한 뒤 실제 폐루프 권한을 검토한다.
