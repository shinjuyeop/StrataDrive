# M12-4 Host 물리 샘플 공급

2026-12-08, 기준 `e8bc4b5f`, 구현 `ff3c9d43`·`2dcfc317`. 실제 Host–Orin NX–CARLA에서 0.5m/s 직선과 곡선을 주행했다. [회차별 분포와 실행물·원본 SHA-256](m12-4-host-supply.json)

**판정.** 렌더 스레드에서 GPU 복사를 동기로 기다리는 경계를 확인하고, 해당 대기를 분리한 경로를 실장했다. 비영상 직선·곡선은 기준과 수정 후 모두 30초 목표 대역과 정상 종료 절차를 마쳤다. 카메라 전용 곡선은 동일 설정 두 회차 중 한 회차만 전체 기준을 통과했다. AI 동시 실행은 두 경로 모두 30초에 도달하지 못했다. 영상 경로의 반복 인수는 미달이며 비동기 readback과 관전자 생략은 명시적으로 선택하는 시험 옵션으로 유지한다.

## 최초 지연과 보호의 순서

기존 곡선 카메라 회차 `m124-cont-curve-capture-1`에서는 Rear Drive가 frame 321을 보유한 상태에서 HV dependency age **30.022ms**로 `LocalInputsUnavailable`을 기록했다. 다음 frame 322의 release에서 게임 스레드가 처음 물리 처리를 확인하기까지 0.019ms가 걸렸다. 첫 확인부터 apply까지 0.704ms, apply부터 센서 취득 시작까지 4.840ms가 걸렸다. 취득이 끝난 뒤 첫 Host wire 기록까지 4.7ms가 더 걸렸다. NX가 이 frame을 디코드한 시각은 Drive 거부 **0.025ms 뒤**였다. 이 회차에서는 물리 계산과 취득 후 전달 시간이 모두 남은 예산을 소모했다. [이전 연속 AI 시험](m12-4-continuous-ai.md)

이번 기준 시험에서 영상 조건 네 회차는 다른 순서로 보호에 들어갔다. 직선의 카메라 전용과 AI 회차에서 첫 보호 물리 frame의 취득 간격은 각각 16.42ms와 16.33ms였다. 두 회차 모두 release에서 첫 확인까지 약 2.3ms, 첫 확인에서 보호 apply까지 약 4.1ms였다. Host가 보호를 택할 무렵 마지막 정상 명령은 다음 10ms 구간과 기존 2ms preview를 더는 덮지 못했다. 기준 AI 직선의 마지막 수용 가능 후보는 Host wire 도착 때 다음 구간에 0.053ms의 여유가 있었지만, UE ingress 시점에는 0.317ms 부족했다. 수신 게이트 통과와 다음 물리 구간 전체에 대한 권한은 별도 계약이다. NX Front와 Rear의 상위 보호 표시는 뒤따라 발생했다. 카메라 곡선의 첫 보호 frame은 release에서 첫 확인까지 5.37ms였다. AI 곡선에서는 첫 확인이 제시간에 이뤄졌지만 UE가 NX 원본 관측의 수신 시각 검사를 통과시키지 못했다. 이 회차의 전체 최대 취득 간격은 13.70ms였다.

직선 기준의 최대 공백은 정상 권한을 잃은 뒤에 발생했다. 카메라 전용은 65.60ms, AI는 71.56ms였고, 예정 release에서 첫 확인까지 각각 56.95ms, 66.32ms가 걸렸다. apply부터 취득 시작까지는 두 경우 모두 2.3ms 이하였다. 물리 공백의 최대값, 최초로 유효 입력을 잃은 시점, 보호 이후 남은 물리 구간을 구별해야 한다.

## 변경과 계측

- 실험용 CARLA 모듈은 960×576 RGB와 Depth capture에서 원천 frame·시각·자세를 보관한다. `blocking`은 GPU copy 뒤 렌더 스레드가 flush와 query 완료를 기다린다. `deferred`는 copy를 제출하고 별도 작업에서 fence가 실제로 준비된 뒤 같은 이미지 형식으로 송신한다. 센서 종류별 최대 3건까지 허용하며 초과 및 형식 오류를 기록한다. 원천 시각·expiry와 권한 판정은 기존 경로를 따른다.
- `STRATADRIVE_M12_SUPPLY_TIMING=1`은 UE post-physics 진입 및 공유 receipt 발행 직후를 기록한다. 발행 시각은 원래 frame 번호를 붙여 다음 receipt로 전달한다. 마지막 frame에는 다음 receipt가 없어 해당 분포의 분모는 4,899다. Host Plant는 실제 receipt 읽기와 EV 정산 시각을 사전 할당한 메모리에 보관하고 실행 후 내보낸다. 최초 보호에서 참이 된 기존 조건도 한 번 기록한다. 판정 순서와 독립 전원 종료는 기존과 같다.
- Host 스케줄링 및 장치 쓰기 카운터 수집을 Plant 시작 직전으로 옮겼다. 지도 로딩이 길었던 기준 카메라 직선에서는 기존 수집기가 물리 시작 전에 종료됐다. 자료가 없는 회차의 커널 대기나 특정 디스크를 원인으로 단정할 수 없다.

동기 대조 직선의 가장 늦은 첫 확인은 release 후 60.98ms였다. 그 구간 중 RGB·Depth 제출에서 GPU query 완료까지 렌더 스레드가 기다린 두 구간의 합은 19.59ms였다. 별도 frame에서 측정한 최대 취득 공백 68.90ms 중 release에서 첫 확인까지는 56.87ms였고, GPU 동기 대기와의 겹침은 19.02ms였다. 중첩 시간은 같은 Host 단조시계의 실측이다. 같은 직선에서 blocking 대비 deferred의 렌더 스레드 GPU 제출 구간 p95는 RGB 4.316→0.000595ms, Depth 4.654→0.000578ms였다. 양쪽에서 RGB·Depth가 각각 490장 도착했다. 남은 게임 스레드 지연의 원인은 이 측정만으로 특정할 수 없다.

## 시험 조건

Town06 직선과 Town03 곡선, 4,900개 물리 구간, 목표 대역 30초, 10ms 물리·1ms actuator·320 solver·기본 Wheel/HV 30/30ms·기존 4ms watchdog을 사용했다. 비영상은 null RHI·inline render이며 영상은 Low 품질, 320×180 offscreen 관전자 창, 실제 960×576 RGB·Depth 10Hz, 시작 전 passive warmup 150 ticks를 사용했다. AI 조건에서는 실제 Orin의 워밍업이 끝난 Nano640 수신기를 연결했다. GT는 주행 제어에 사용하지 않았다. WAL·wire 예약·solver spool·최종 정산은 세 조건에서 동일하다. 종료 후 원본과 환경·해시 파일은 회차별 새 디렉터리에 보존했다. 일부 기준 회차는 격리 모듈의 오프라인 컴파일과 시간이 겹쳤다. Host GPU의 0.5초 NVML 표본은 후반 회차에만 있어 단일 전후 회차로 렌더 방식의 전체 개선율을 추정하지 않았다.

## 실제 Drive 입력 만료 사례

동기 대기를 없앤 **직선 카메라 회차**에서도 frame 420은 예정 release보다 10.757ms 늦게 첫 확인을 받았다. apply에서 post-physics 진입까지 4.716ms가 더 걸려 419→420 취득 완료 간격이 **21.214ms**가 됐다. NX Drive는 아직 frame 419를 보유했고, 원래 Wheel/HV source age는 15.984ms, HV dependency age는 **30.105ms**였다. 새 frame이 취득을 마치기 전에 Drive가 거부했다. Host Plant에서 처음 참이 된 보호 조건은 NX 권한 회수였다. 이 공백 동안 10ms 주기·320 solver와 30/30ms 거부 판정은 그대로 작동했다.

같은 회차의 최악 공백을 포함하는 1.058초 스케줄러 표본에서 게임 스레드의 누적 runnable 대기는 0.101ms, major fault는 0건이었다. 이 관측은 그 45.19ms의 release 지연을 CPU run queue 대기가 지배했다는 설명과 맞지 않는다. 동일 1초 안에 SSD와 HDD 모두 쓰기 활동이 있었다. 장치 전체 누적 카운터만으로 특정 프레임의 파일 쓰기 대기를 계산할 수 없다. GPU query를 제거한 후에도 장면 렌더와 엔진 프레임 동기화가 남아 있어, 전용 시험의 관전자 화면 그리기 생략을 별도 조건으로 비교했다.

수정 후 카메라 곡선의 첫 통과 회차에서는 release→첫 확인 p95 0.007ms, apply→post-physics 진입 1.076ms, 취득 완료→receipt 발행 0.383ms, 발행→Host Plant 읽기 0.523ms, receipt 정산 0.056ms, 첫 Host wire→NX 디코드 상한 0.721ms였다. apply→post-physics는 320 solver가 실행된 구간 전체를 포함한다. 각 단계의 백분위는 따로 산출했다. solver 단독 CPU 시간으로 해석하거나 p95들을 합산해서 전체 지연으로 사용할 수 없다.

반면 수정 후 AI 직선은 물리 취득 최대 **12.03ms**, 생략 release **0건**, RGB·Depth 및 추론 소비 **490/490**이었지만 목표 속도 대역은 **1.76초**였다. NX Rear Drive watchdog이 먼저 기록됐고 Host Plant는 NX 권한 회수를 관측했다. Drive의 최초 snapshot은 상위 보호, HV source 11.724ms, dependency 21.734ms였다. 이 회차에서 Host 물리 공급 공백을 보호의 원인으로 볼 수 없다.

## 같은 경로에서 측정한 전후 결과

간격은 연속 CARLA 취득 완료 4,899쌍의 nearest-rank 분포다. 20ms 초과 건수와 엔진이 실제 건너뛴 wall release는 별개다. 정상 권한 시간은 연속된 정상 물리 apply부터 마지막 취득 완료까지, 대역 시간은 기존 주행 판정기의 실측값이다. age는 정상 물리 구간에 확실히 속한 NX Drive release에서 보유한 원천 시각으로 계산한 최댓값이다. 전체 release 분포와 최초 고장 snapshot은 JSON에 있다.

| 경로 | 입력 | 변경 | 취득 p95 / p99 / 최대 ms | 20ms 초과 / 생략 슬롯 | 정상 권한 / 목표 대역 s | Wheel source / HV source / HV dep. 최대 ms | 정상 정차 / EndAck / 공동 인수 |
|---|---|---|---|---:|---|---|---|
| 직선 | 비영상 | 기준 | 11.18 / 11.44 / 12.05 | 0 / 0 | 34.28 / 30.18 | 9.36 / 9.36 / 19.36 | O / O / O |
| 직선 | 비영상 | 수정 | 10.88 / 11.17 / 11.69 | 0 / 0 | 34.28 / 30.18 | 9.35 / 9.35 / 19.35 | O / O / X |
| 곡선 | 비영상 | 기준 | 11.08 / 11.38 / 14.11 | 0 / 0 | 34.28 / 30.18 | 14.20 / 14.20 / 24.19 | O / O / X |
| 곡선 | 비영상 | 수정 | 11.18 / 11.37 / 11.57 | 0 / 0 | 34.29 / 30.18 | 14.20 / 14.20 / 24.15 | O / O / O |
| 직선 | 카메라 | 기준 | 10.38 / 12.09 / 65.60 | 2 / 13 | 0.78 / 0.00 | 8.89 / 8.89 / 18.89 | X / X / X |
| 직선 | 카메라 | 동기 대조 | 10.32 / 15.92 / 68.90 | 10 / 67 | 0.09 / 0.00 | 13.58 / 13.58 / 23.65 | X / X / X |
| 직선 | 카메라 | 수정 | 10.21 / 16.16 / 52.78 | 11 / 55 | 1.33 / 0.00 | 14.60 / 14.60 / 28.72 | X / X / X |
| 곡선 | 카메라 | 기준 | 10.19 / 10.50 / 27.26 | 1 / 4 | 7.50 / 4.46 | 8.83 / 8.83 / 18.83 | X / X / X |
| 곡선 | 카메라 | 수정 | 10.81 / 11.00 / 13.83 | 0 / 0 | 34.28 / 30.18 | 13.56 / 13.56 / 23.69 | O / O / O |
| 곡선 | 카메라 | 수정 R2 | 10.13 / 10.55 / 37.04 | 5 / 30 | 3.85 / 0.81 | 8.87 / 8.87 / 18.87 | X / X / X |
| 직선 | 카메라+AI | 기준 | 10.76 / 14.16 / 71.56 | 7 / 51 | 2.00 / 0.00 | 13.62 / 13.62 / 23.69 | X / X / X |
| 직선 | 카메라+AI | 수정 | 10.14 / 10.31 / 12.03 | 0 / 0 | 4.80 / 1.76 | 13.80 / 13.80 / 23.75 | X / X / X |
| 직선 | 카메라+AI | 수정+관전자 생략 | 10.23 / 10.47 / 14.88 | 0 / 0 | 6.57 / 3.53 | 13.95 / 13.95 / 23.92 | X / X / X |
| 곡선 | 카메라+AI | 기준 | 10.26 / 10.47 / 13.70 | 0 / 0 | 3.31 / 0.27 | 13.53 / 13.53 / 23.74 | X / X / X |
| 곡선 | 카메라+AI | 수정 | 10.10 / 14.99 / 40.77 | 6 / 47 | 3.48 / 0.43 | 13.65 / 13.65 / 23.83 | X / X / X |
| 곡선 | 카메라+AI | 수정+관전자 생략 | 10.19 / 10.28 / 11.48 | 0 / 0 | 3.89 / 0.85 | 9.01 / 9.01 / 19.01 | X / X / X |

비영상은 네 회차 모두 물리 정차, 접촉기 개방, HV-off 및 EndAck를 확인했고 NX의 Plant·Central·Front·Rear가 종료 코드 0을 반환했다. 기준 곡선과 수정 후 직선은 NX 패킷 캡처 소켓에서 각각 39건과 257건이 누락돼 공동 인수에 실패했다.

카메라 전용 곡선 첫 회차는 목표 대역 30.18초, 정차 요청 후 물리 정지 1.134초, 정상 정차 절차 완료 1.857초였다. 두 번째 회차에서는 정상 물리 구간의 취득 간격 최대가 10.52ms였다. 보호가 시작된 frame 685의 간격도 9.87ms였다. 그 직전 정상 명령 후보 8131은 Host 도착 시 다음 구간 여유가 0.004ms였고 UE ingress에서는 이미 0.204ms 부족했다. 이어서 UE가 후보 8135의 수신을 거부했다. Host Plant의 최초 보호 조건은 `CARLA_server_trip`이었고 NX Front의 첫 보호 기록은 그로부터 7.58~8.30ms 뒤였다. 전체 최대 공백 37.04ms는 이미 보호 중인 frame 1087에서 발생했다. 같은 설정에서 2회 연속 성공을 확보하지 못해 반복 인수를 보류했다.

16개 주행 회차 모두 4,900개 원천 물리 frame이 연속됐고, receipt·EV 정산 9,800/9,800건을 보존했다. solver 설정은 320이었다. 정상 주행을 끝낸 다섯 회차에서는 4,900개 frame 모두 320개 표본을 기록했다. 조기 보호 회차에는 실제 solver 표본 수가 0인 frame이 있으며, 회차별 320건·0건 분포를 JSON에 보존했다. 만료된 물리 권한의 적용은 0건이었다. 조기 보호된 영상 회차에서는 물리 저널이 끝까지 남아도 NX 연결 종료로 최종 EndAck가 성립하지 않았다. 표의 공동 인수에는 프로세스 종료와 기록 조건도 포함했다.

## 관전자 화면과 센서 영상

추가 AI 대조에서는 전용 offscreen 관전자 화면 그리기만 생략했다. 이 CARLA 0.9.16 빌드에서 해당 episode 설정은 `GameViewport->bDisableWorldRendering`에 전달된다. 적용값을 다시 읽었고, 실제 센서 frame·영상 해시·NX 추론 결과를 별도로 확인했다. 두 경로 모두 실제 RGB·Depth 490쌍과 추론 결과 490건이 남았다.

| AI 경로 | 관전자 화면 | 취득 간격 최대 ms | 생략 release | 목표 속도 대역 s | 취득→소비 p95 ms | 100ms 이내 | NX 유효 장면 |
|---|---|---:|---:|---:|---:|---:|---:|
| 직선 | 유지 | 12.03 | 0 | 1.76 | 100.25 | 462/490 | 396/490 |
| 직선 | 생략 | 14.88 | 0 | 3.53 | 106.70 | 69/490 | 0/490 |
| 곡선 | 유지 | 40.77 | 47 | 0.43 | 93.60 | 483/490 | 434/490 |
| 곡선 | 생략 | 11.48 | 0 | 0.85 | 102.86 | 249/490 | 192/490 |

관전자 화면을 생략한 곡선은 물리 공백이 줄었지만 NX Front Steering의 4ms watchdog이 작동했다. 두 경로 모두 유효 장면 수가 줄었고 30초 정상 주행은 실패했다. 이 옵션은 비교용으로 남긴다. 이 측정의 모델·카메라·추론 권한은 기존 shadow와 같다.

## 보호 정차 후 전원 종료 회귀

수정 실행물에서 별도로 800개 물리 frame의 Wheel 입력 상실을 주입했다. 주입 후 23.14ms에 보호를 선택하고, 638.45ms에 정지했다. 마지막 이동 표본 기준 정지 거리는 0.0282m였다. Power는 유효한 저전류를 100.030ms 관측한 뒤 접촉기를 개방했다. frame 654에서 0.375A·399.98V·접촉기 비트 3, frame 656에서 0.25A·399.98V·비트 0, frame 708에서 29.71V·비트 0을 관측하고 Off에 진입했다. 마지막 NX 버스 전압은 1.52×10⁻¹¹V였다. frame 1274에서 최종 정산과 EndAck가 일치했고 Host Plant와 NX의 네 프로세스가 종료 코드 0을 반환했다. 고장별 인수는 통과했다. 상위 NX 정상 주행용 시험기는 코드 1을 반환했다. [이전 보호 정차 기준](m12-4-protected-hv-off.md)

주행 16회와 고장 주입 1회 각각의 복원 기록 및 마지막 설치 파일을 대조했다. 원래 CARLA 모듈 SHA-256은 `099f15274e768049c774166b17eb55838e672f9098f7d9e9f89aeddab6f81134`였다. 이번 비교에는 동일한 NX 어댑터 실행물을 사용했다. 장비에 남긴 환경 파일과 실행물 해시는 회차별로 조회할 수 있다.

## 남은 지연 경계

물리 공급에서 다음으로 분리할 대상은 카메라 노출 직후 게임 스레드가 다음 release를 확인하기 전의 엔진 프레임 대기다. 렌더 명령 제출·완료와 게임 스레드의 동기화 진입·복귀를 같은 frame에 연결하면 비동기 readback 후에도 남은 20ms 초과 공백 중 어느 구간을 줄일 수 있는지 판단할 수 있다. 정상 대역 재현에는 독립적인 NX Drive watchdog과, 정상 취득 주기에서도 다음 10ms 구간을 덮는 명령이 UE에 늦게 도착한 경로를 각각 확인해야 한다. 입력 age 한도, watchdog, 승인 가능한 명령의 만료 기준은 이번 실측대로 유지한다.

## 재현과 회귀

장비의 시험 원본은 `/e/stratadrive-m12-4/m124-hs-*`에 있다. 동일 라벨로 덮어쓰지 않는다. 공개 실행 진입점은 `deploy/m12_2r/run_integrated.sh`이고, 아래 보관된 장비 wrapper는 해당 진입점의 환경·원본 모듈 복원·NX 수신기 준비를 함께 처리한다. 새 빌드 디렉터리로 실험 모듈을 만들려면 다음 명령을 사용한다.

```bash
source build/m12-2-host/local.env
q=/e/stratadrive-m12-4/host-supply-v1
cmake --build build/m12-2r-cont/native --target m12_remote_wall_plant
python3 tools/carla/m7_nodrive/build_endurance.py --engine "$CARLA_ENGINE" \
  --source "$CARLA_SOURCE" --output "$q/rebuild-01" --wall-camera
STRATADRIVE_M12_SUPPLY_TIMING=1 STRATADRIVE_M12_CAMERA_READBACK=blocking \
  bash "$q/matrix-candidate" repro-block-01 camera-straight
STRATADRIVE_M12_SUPPLY_TIMING=1 STRATADRIVE_M12_CAMERA_READBACK=deferred \
  bash "$q/matrix-candidate" repro-01 plain-straight plain-curve camera-straight camera-curve ai-straight ai-curve
python3 deploy/m12_2r/audit_host_supply.py /e/stratadrive-m12-4/m124-hs-straight-after-camera
python3 deploy/m12_2r/inspect_interrupted_release.py /e/stratadrive-m12-4/m124-hs-straight-before-camera
```

보관된 wrapper는 실측 당시의 `module-traced`와 `plant-timing`을 선택한다. 새 빌드로 재현할 때는 wrapper의 모듈 디렉터리와 `M12_REMOTE_PLANT`를 새 실행물로 지정한다. 비영상에서는 원래 null RHI를 쓰고, 카메라 전용은 `continuous/capture.json`, AI는 `host-supply-v1/ai.json`과 `continuous/receiver-metric n 55436`을 사용한다. 카메라와 AI에 공통으로 작은 관전자 창을 유지했다. 화면 생략 대조에만 `STRATADRIVE_M12_SKIP_SPECTATOR_DRAW=1`을 추가한다. 보관 wrapper 없이 같은 장비에서 실행할 때는 해당 회차의 `.env`를 새 셸에 로드하고 새 라벨을 지정한다. NX 수신기, 후보 모듈 설치·복원, 통합 실행 진입점의 직접 호출 순서는 기존 절차를 따른다. [장비 재현 절차](m12-4-continuous-ai.md#재현과-회귀)

회귀는 **native 1,720/1,720**, **M4 17/17**, **wire 4/4**, **WAL 6/6**, **bounded clock 8/8**을 통과했다.

```bash
ctest --test-dir build/m12-2b-host/native -E '^M4AsyncRuntime\.' --output-on-failure
ctest --test-dir build/m12-2b-host/native -R '^M4AsyncRuntime\.' --output-on-failure
PYTHONPATH=deploy/m12_2 python3 -m unittest deploy/m12_2/test_wire.py
PYTHONPATH=deploy/m12_2r python3 -m unittest deploy/m12_2r/test_bounded_clock.py
python3 deploy/m12_2r/test_wall_journal.py \
  build/m12-2r-cont/native/tests/integration/carla/m7_1g/m12_wall_journal_probe "$q/wal-repro-01"
```
