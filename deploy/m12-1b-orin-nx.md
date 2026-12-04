# M12-1B Orin NX 인지·무손실 전송 최적화

2026-12-04 KST · 기준 `4d534763`.
[M12-1 배포와 기준](m12-1-orin-nx.md) · [M12-0 전송 기준](m12-0-orin-nx.md)

## 비교 범위와 사전 게이트

M11/M12-1의 D-FINE-M960은 단일 원본 2K 영상에서 고정 960 입력과 출력 세 개를
사용한다. M10의 등록 6-region 인지에는 별도 보조 모델, 보정 출력과 분류기가 포함된다.
단일 뷰와 여섯 영역의 측정·품질 분모를 분리한다. 단일 뷰에는 M12-1 원본 3장과 독립
48장, 기존 class·threshold·Pillow tensor 계약을 사용한다. 각 새 resize는 tensor
SHA-256 일치가 필요하다. FP32 엔진은 기존 0.05px·confidence 0.0001 허용치를 적용한다.
FP16 후보는 클래스·개수 일치, 연결된 박스의 IoU ≥0.98, confidence 차 ≤0.02를 적용한다.
차량·보행자의 누락은 한 건도 허용하지 않는다. FP16의 통과는 이 소형 후보 게이트에
한정되며 M10 등록 6-region 전체 정밀도·재현율 판정은 기존 독립 레이블을 요구한다.
[M12-1 검출 계약](m12-1-orin-nx.md#d-fine-m960-cuda) · [M10 배치와 기존 평가](../docs/test-plan/evidence/m10_quality_pipeline_v4/README.md)

프레임은 10Hz로 취득하고 대기 슬롯 하나의 최신 값을 유지한다. 최초 capture 뒤 100ms를
넘어선 결과는 폐기한다. 40ms는 RGB/Depth 전달 비교에 사용한다. 모델과 설정에는 원래
expiry·authority를 유지하며, 폐루프 결과는 이 모델 재생에서 판정하지 않는다.

## MAXN과 기준선

기존 보드 설정을 읽기 전용으로 조사했다. `nvpmodel -q`는 **MAXN ID 0**,
CPU 0–7 online, `schedutil`, CPU 상한 1,984MHz, GPU 상한 918MHz, EMC 상한
3,199MHz를 보고했다. 설정 목록에서 MAXN SUPER와 40W를 확인하지 못했다.
`nvpmodel -q --verbose`의 실제/설정값은 FBP mask **0/2**, TPC mask **0/240**,
GPU power control **auto/on** (disable 행은 **auto/auto**)이었다. 클록 상한 설정의
unlimited 값과 커널의 실제 상한을 각각 기록했다. 재부팅·재플래싱·`jetson_clocks`·
전력 제한 변경 없이 같은 모드에서 측정했다.

NX 작업 경로는 `~/stratadrive/m12-1b-4d534763`이다. Host의 원시 결과와 시험 스크립트는
`build/m12-1b-host`에 있으며 엔진·입력 파일·라이브러리는 저장소 밖의 배포 경로와
Git 제외 경로에 두었다. 이전 M12-1은 15W 표시와 실제 활성 코어·클록의 불일치가
있어 엄밀한 전력 모드 대조로 사용하지 않았다. M12-1의 동일 원본 3장, 준비 12회,
180회를 MAXN에서 재실행한 A0가 이번 기준이다.

## 단일 뷰 인지 성능

각 셀의 단위는 ms이며 평균 / p50 / p95 / p99 / 최대 순서다. 전처리에는 원본 BGRA 입력의
채널 정렬·health gate·960×960 bilinear·FP32 NCHW 배치를 포함한다. I/O 복사와 실행 동기화는
추론에 포함하고 디스크·검증 해시는 제외했다. 최초 세션의 시작과 첫 프레임은 별도다.
A0의 전처리 p95는 단계별 37.85ms (채널)와 60.35ms (resize·tensor)였다. 아래의 A0
전처리 합계 통계는 같은 프레임의 두 단계 시간을 더해 계산한다.

| 후보 / 준비 후 반복 | 전처리 | GPU 추론과 I/O | 후처리 | 전체 | 100ms 미달 |
| --- | --- | --- | --- | --- | ---: |
| A0 ORT FP32 + Pillow / 180 | 89.77 / 87.57 / 98.08 / 99.87 / 100.75 | 195.72 / 195.76 / 196.29 / 196.68 / 197.08 | 0.97 / 0.95 / 1.06 / 1.22 / 2.00 | 286.46 / 284.38 / 295.03 / 296.68 / 296.91 | 180 |
| ORT FP32 + C++ / 120 | 37.91 / 37.64 / 41.02 / 41.60 / 41.80 | 197.73 / 197.77 / 198.14 / 198.33 / 198.45 | 0.96 / 0.93 / 1.07 / 1.84 / 1.98 | 236.64 / 236.43 / 239.53 / 240.40 / 240.86 | 120 |
| **ORT FP32 + CUDA** / 120 | 18.71 / 18.28 / 21.62 / 21.98 / 22.70 | 197.80 / 197.84 / 198.19 / 198.34 / 198.50 | 0.92 / 0.92 / 1.00 / 1.06 / 1.17 | **217.47 / 217.06 / 220.50 / 221.11 / 221.70** | 120 |
| A1 TensorRT FP32 + Pillow / 90 | 88.65 / 88.59 / 89.00 / 89.52 / 89.59 | 173.32 / 173.32 / 173.58 / 173.75 / 173.93 | 0.95 / 0.92 / 1.21 / 1.27 / 1.33 | 262.95 / 262.89 / 263.70 / 263.96 / 264.18 | 90 |
| A1 TensorRT FP32 + CUDA / 120 | 16.31 / 16.21 / 17.19 / 17.43 / 18.32 | 173.99 / 173.96 / 174.30 / 174.47 / 174.51 | 0.93 / 0.91 / 1.12 / 1.23 / 1.24 | 191.26 / 191.20 / 192.28 / 192.46 / 193.49 | 120 |
| A3 혼합 정밀도 + Pillow / 90 | 89.19 / 89.17 / 89.52 / 89.72 / 90.54 | 168.36 / 168.35 / 168.56 / 168.71 / 168.83 | 1.00 / 0.99 / 1.08 / 1.12 / 1.30 | 258.59 / 258.55 / 258.98 / 259.25 / 260.41 | 90 |
| A3 혼합 정밀도 + CUDA / 120 | 16.59 / 16.58 / 17.32 / 17.49 / 17.52 | 168.30 / 168.28 / 168.61 / 168.86 / 169.04 | 1.02 / 0.98 / 1.19 / 1.35 / 1.39 | 185.95 / 185.92 / 186.71 / 186.87 / 186.97 | 120 |

A0의 세션 생성 / 최초 전체 프레임은 1,415.9 / 1,082.9ms였다. CUDA 전처리+ORT는
800.0 / 659.5ms, A1+CUDA는 504.8 / 259.8ms, A3+CUDA는 534.1 / 260.4ms였다.
ORT+CUDA는 A0 대비 전체 p95를 **25.3%** 낮췄다. GPU 추론은 약 198ms로 가장 큰
병목이다. 기존 C++ 고정 소수점 필터와 CUDA 두 단계 필터는 모두 Pillow 11.3.0의
정수 rounding과 원본 채널 순서를 사용한다. CUDA 경로에서 기존 health gate와 사전 할당
NCHW workspace를 재사용했다. 이 후보의 GPU resize는 pinned 전송 후 RGB를 Host로
되받아 ORT에 전달한다. GPU tensor 직접 전달과 zero-copy 성능은 미측정이다.

## TensorRT 엔진과 품질 판정

TensorRT 10.16.2.10에서 weight SHA-256과 원본 shape를 유지했다. Batch 1에 입력은
`images: float32 [1,3,960,960]`, `orig_target_sizes: int64 [1,2]`, 출력은
`labels: int64 [1,300]`, `boxes: float32 [1,300,4]`, `scores: float32 [1,300]`이다.
TF32를 해제하고 고정 shape, 4,096MiB workspace, tactic 측정 평균 1회와 최대 1개를
사용했다. 엔진 파일은 보드에서 별도 기록하고 출력 버퍼를 재사용했다. 실제 tensor를
적재한 독립 `trtexec` 프로파일의 GPU p95는 A1 171.36ms, A3 166.29ms였다.
두 후보의 상위 연산은 backbone stage 2·3 하향 convolution으로 각 평균 9.3~9.6ms였다.
CLI 출력도 Python 엔진 실행의 첫 F04 차이를 재현했다.

| 후보 | 보드 결과 | 판정 |
| --- | --- | --- |
| A1 FP32 | 엔진 생성 24.3초 수준, 실제 원본 실행. F04 3장 중 차량 2건 누락. 독립 48장 중 기준 불일치 36장, 대응 검출 최대 confidence 오차 0.09698, 최소 IoU 0.89019. | **제외** |
| A2 FP16 | FP16을 허용한 weakly typed 빌드에서 KTM convolution timing `shader != nullptr` 오류 또는 tactic build 시간 한도에 도달했다. JIT convolution을 제외한 verbose 재시도에서도 stem2a Half convolution에서 대응 base shader 누락을 확인했다. stem2a/2b만 FP32로 둔 추가 시도에서도 유효 엔진을 확보하지 못했다. | **BLOCKED** |
| A3 혼합 | Conv·Reduce·Softmax·Pow를 FP32로 강제하고 나머지에 FP16 허용. 엔진 생성 51.3초 수준, 실제 원본 실행. F04 3장 모두 위치·confidence 게이트 미달. 독립 48장 중 35장 불일치, 최소 IoU 0.82456, 최대 confidence 오차 0.31114. | **제외** |
| ORT + CUDA 전처리 | 고정 3장과 독립 48장 모두 tensor SHA와 최종 검출 수·클래스 유지, 독립 최대 박스 차 0.000366px·confidence 차 7.75×10⁻⁷. | **기능용 후보** |

첫 `trtexec` 시도의 workspace 접미사 `MiB`는 이 버전에서 바이트로 해석됐다.
`4096M` 및 Python의 명시적인 바이트 단위로 수정했다. 높은 builder level에서 오랜 tactic
선정을 피하기 위해 맞춰 둔 조건을 사용했다. A1·A3은 같은 원본 tensor에서 최종 검출
차이가 재현됐다. 근본 연산 결함의 위치는 미확정이다. 이 후보로 정상 정차 권한을
평가하거나 교체하지 않았다. [TensorRT 정밀도 제어](https://docs.nvidia.com/deeplearning/tensorrt/10.x.x/inference-library/precision-control.html)

## M10 등록 평가와 6-region

단일 뷰 후보에서 기존 M10 독립 11개 장소의 891장과 기존 GT, IoU matching 및
전체·클래스별 수용 기준을 재사용했다. 6-region의 벤치마크 Precision 94.14%,
Recall 96.06%는 기존 전체 M10 검출기의 기록이다. 새 비교는 같은 M10 입력에서
Host **단일 뷰 ORT FP32**와 NX **단일 뷰 ORT FP32 + CUDA 전처리**를 사용했다.
Host의 GPU 커널 모듈 580.178.04와 시스템 라이브러리 580.196.07의 불일치는 공식
Ubuntu snapshot의 580.178.04 패키지를 서명·해시로 검증한 뒤 시험 프로세스에만
로드해 해결했다. Host와 NX의 시스템 패키지는 변경하지 않았다.

| 항목 | Host 단일 뷰 | NX CUDA 전처리 + ORT 단일 뷰 |
| --- | ---: | ---: |
| 전체 precision / recall | 84.98% / 82.16% | 84.98% / 82.16% |
| TP / FP / FN | 1,607 / 284 / 349 | 1,607 / 284 / 349 |
| 보행자 recall / 차량 recall | 67.10% / 88.33% | 67.10% / 88.33% |
| 자전거 / 오토바이 recall | 80.61% / 72.73% | 80.61% / 72.73% |
| 버스 / 트럭 recall | 99.39% / 82.58% | 99.39% / 82.58% |
| 소형 객체 / 원거리 대상 recall | 73.76% / 76.77% | 73.76% / 76.77% |

891장 전부 RGB·tensor 해시와 검출 개수·순위별 클래스가 같았다. 대응 검출의 최대 박스
차는 0.000732px, confidence 차는 0.001253이었다. IoU 연계의 신규 검출 손실·추가
각 0건으로 정차에 관계된 차량·보행자에서도 추가 누락이 없었다. 단일 뷰 양쪽은 M10의
절대 precision 85%와 최소 클래스 recall 70%를 함께 통과하지 못했다. 기존 전체
6-region 모델과 후처리의 품질 기록을 유지한다. Safety Supervisor 및 실제 정차 판정은
분산 폐루프 시험에서 검사한다.

등록 M10의 별도 SHA 고정 batch-six ONNX를 실제 RGB의 기존 뷰 0·1·3·5·7·9 tensor로
NX ORT에서 실행했다. 입력 [6,3,960,960], 출력 9개를 확인했고, cold 1,808.81ms,
준비 후 7회 p95 1,494.73ms, 반복 출력 일치였다. 같은 tensor의 Host p95는 134.19ms
(4회)였다. 두 장비의 순위별 class ID가 다른 항목은 12개이고 해당 최대 confidence는
0.0296이었다. 이 시간은 batch 엔진 호출만 포함한다.
보조 모델·분류기·후처리를 합친 전체 6-region NX 포트와 해당 891장 재채점은 OPEN이다.

## 10Hz 재생과 자원

원본 RGB 3장을 메모리에 적재한 뒤 60초 동안 600개의 10Hz capture를 발행했다.
고정 단일 worker, 대기 슬롯 하나, 원래 source 기준 100ms를 사용했다. 단독 시험은
276장 완료(4.59장/s), 대기 덮어쓰기 320건, 실행 전 만료 4건, 실행 후 만료 276건이었다.
결과 age 평균/p50/p95/p99/최대는 267.16/267.61/313.54/315.78/317.27ms였다.
대기 p95는 94.51ms였다. 유효 발행 0건이며 완료 시각으로 취득 시각을 갱신하지 않았다.

| MAXN 시험, tegrastats | CPU 코어 평균 | GPU 평균/최대 | 시스템 RAM 최대 | CPU/GPU 최고 °C | VDD_IN 평균/최대 W |
| --- | ---: | ---: | ---: | ---: | ---: |
| A0 180회 | 9.90% | 62.65% / 99% | 2,668MB | 66.09 / 67.19 | 16.09 / 18.30 |
| CUDA+ORT 120회 | 8.04% | 82.44% / 99% | 3,854MB | 69.38 / 70.53 | 17.44 / 18.71 |
| A1+CUDA 120회 | 11.36% | 85.61% / 99% | 3,393MB | 70.22 / 72.13 | 15.91 / 17.31 |
| A3+CUDA 120회 | 11.85% | 83.13% / 99% | 3,408MB | 70.22 / 72.41 | 15.67 / 16.78 |
| CUDA+ORT 891장, 6분 30초 | 10.23% | 49.56% / 99% | 4,003MB | 70.38 / 71.75 | 13.35 / 15.61 |
| CUDA+ORT 10Hz 단독 | 8.38% | 84.43% / 99% | 3,867MB | 74.03 / 75.63 | 18.14 / 20.99 |
| CUDA+ORT 10Hz + GRU 20Hz | 8.54% | 79.14% / 99% | 3,940MB | 75.41 / 77.00 | 17.49 / 19.64 |

GRU 동시에는 600장 중 276장 완료, 319장 덮어쓰기, 실행 전 만료 5건, 실행 후 만료
276건과 유효 발행 0건을 기록했다. 결과 age 평균/p50/p95/p99/최대는
268.61/268.09/312.48/319.84/320.49ms였다. 해당 구간 안의 GRU 추론은 1,204회,
p95 2.74ms, GRU 발행 간격 p95 50.17ms였다. GRU 가중치와 실행 경로는 기존 것을 사용했다.

별도 70초 sysfs 샘플에서 GPU 918MHz, EMC 2,133 또는 3,199MHz였고 cooling-device
thermal alert는 관측 0건이다. 종료 snapshot에서도 alert 0이었다. 하드웨어 이벤트
전체 카운터는 미측정이다. CUDA+ORT 준비 후 반복의 프로세스 최대 RSS는 약
1,727MiB였다. 장치 공유 메모리는 11.31GiB free / 15.23GiB total로 조회됐다.
VDD_IN은 순간 보드 입력이며 설정된 전력 모드 ID와 별도로 기록한다.

## 1GbE 전달 및 무손실 복원

정지·이동·직선·곡선·보행자·선행차를 포함한 여덟 기록에서 동일 RGB·Depth 24쌍을
비교했다. Host libzstd 1.4.8, NX libzstd 1.5.5, level 1. 고정 I/O workspace로 CLI와
중간 파일을 제거했다. NX는 NEON으로 채널 차분/복원을 적용하고, RGB 수신이 끝나면 Depth
수신과 RGB 복원을 겹친다. C2의 RGB는 G 기준의 `B−G, G, R−G, A`와 수평 차분을
8bit 모듈러로 적용했다. Depth는 모든 채널과 알파를 보존하는 수평 차분만 적용했다.
호스트 archive와 복원 바이트를 SHA-256으로 대조해 표현별 **48/48 plane**이 일치했다.
반복용 synthetic BGRA와 잘린 프레임 거절을 두 아키텍처에서 확인했다.

| 표현 | 압축 후 RGB / Depth p95 MB | Host 압축 p95 RGB / Depth | NX payload 읽기 p95 RGB / Depth | NX 복원만 p95 RGB / Depth | NX 수신 시작 → pair 검증 p95 |
| --- | --- | --- | --- | --- | ---: |
| C0 BGRA Zstd | 7.11 / 2.98 | 38.60 / 12.03ms | 60.41 / 25.48ms | 52.77 / 35.49ms | 146.55ms |
| C1 채널 분리·수평 차분 + Zstd | 5.22 / 1.12 | 39.66 / 17.41ms | 44.57 / 9.57ms | 50.39 / 20.83ms | 115.69ms |
| **C2 RGB 가역 색차·수평 차분 + Zstd** | 4.69 / 1.12 | 35.05 / 14.36ms | 39.75 / 9.56ms | 36.19 / 27.88ms | **108.13ms** |

동일 RGB의 C2 byte 합은 C1보다 8.63% 감소했다. C2에서 NX 수신 시작→pair 검증의
평균/p50/p95/p99/최대는 **100.63/104.24/108.13/110.31/110.94ms**,
Host 압축 시작→원본 검증 ACK는 **147.47/149.15/156.01/156.92/157.14ms**였다.
M12-0 수신량 930.79Mb/s를 적용한 C2 pair의 직렬화만 p95 **49.23ms**, 최대
**50.95ms**다. 변환·복원 CPU를 줄여도 이 1GbE 경로의 40ms 위상은 미달한다.

동일 24쌍을 C2로 보내고 NX에서 CUDA 전처리+ORT로 RGB를 실행하는 결합 재생에서
원본 48 plane 검증을 다시 통과했다. Host 압축 시작→추론 완료 ACK의
평균/p50/p95/p99/최대는 **428.31/414.21/428.17/729.18/819.03ms**였다.
최초 실행을 포함한다. 이는 한 쌍씩 구동하는 진단이며 Host 시계의 왕복 시간이다.
NX의 수신·복원·추론 구간은 NX 시계로 측정했다. 원본 frame·취득 시각을 전송하고
서로 다른 장비의 monotonic 값을 직접 뺀 수치는 사용하지 않았다. 이 TCP 연결은
M12-2 전체 데이터·Actual·권한 wire를 정의하지 않는다.

## 판정과 M12-2

| 게이트 | 결과 |
| --- | --- |
| MAXN A0 재측정, ARM64 engine·backend·codec 검증 | **PASS** · FP32·혼합 engine 실행, 순수 FP16 **BLOCKED** |
| Pillow tensor와 단일 뷰 ORT의 배포 동등성 | **PASS** · 독립 891장 IoU 수용 결과 동일, 기존 M11 알고리즘·보호 계약 보존 |
| TensorRT 후보 수용 | **FAIL** · F04 및 독립 품질 게이트 미달, 런타임 선택에서 제외 |
| 100ms·10Hz, 40ms 전달 위상 | **FAIL** · 10Hz 재생 유효 발행 0건, 최선 무손실 1GbE 경로에서도 직렬화 p95 49.23ms |
| M10 전체 6-region의 NX 포트·재채점, 실제 폐루프 수용 | **OPEN** · 기존 M10 판정 및 M11 Simulation-time Functional Integration 유지 |

M12-2의 **시뮬레이션 시간 기능 연결**은 CUDA 전처리+ORT, C2 무손실 형식, 동일 GRU와
기존 safety 계약으로 시작할 수 있다. 실제 시간 10Hz 경로에서는 GPU 추론과 1GbE 영상
직렬화가 각각 기한을 넘긴다. 후속 성능 후보의 모델·정밀도 변경에는 동일 입력과 실제
차량·보행자 품질 게이트를 적용한다. 데이터 형식은 가역 복원을 유지하고, `source`·`expiry`·
`authority`·Actual/P05·EV 정산은 [M12-0 설계](m12-0-orin-nx.md)를 따른다.

## 재현

NX에서 이번과 같은 보드 모드와 JetPack/CUDA/TensorRT를 확인한다. Python 3.12
프로젝트 환경에 기존 M12-1의 ORT GPU wheel과 NumPy·Pillow·OpenCV pin을 유지하고
`cuda-bindings==13.2.0`을 추가했다. TensorRT 10.16.2.10은 보드의 시스템 패키지에서
읽는다. 별도 `--system-site-packages` 가상환경을 사용해 기존 M12-1 환경을 보존했다.

```sh
export PYTHONPATH="$SOURCE_ROOT"
export OMP_WAIT_POLICY=PASSIVE OMP_NUM_THREADS=4 OPENBLAS_NUM_THREADS=1

# 새 시험 디렉터리에서 실행한다. 후보별 빌드·실패 로그를 보존한다.
STRATADRIVE_TRT_PYTHON="$NX_PYTHON" \
  bash "$SOURCE_ROOT/deploy/m12_1b_build.sh" "$SOURCE_ROOT" "$DFINE_ONNX"

cuda_hash=$(sha256sum deps/cuda_resize.so | cut -d ' ' -f 1)
bash "$SOURCE_ROOT/deploy/m12_measure.sh" results/cuda-ort \
  "$NX_PYTHON" "$SOURCE_ROOT/deploy/m12_1b_perception.py" \
  "$DFINE_ONNX" "$DFINE_MANIFEST" "$SMOKE_IMAGES" results/cuda-ort.json \
  --resize cuda --library deps/cuda_resize.so --library-sha256 "$cuda_hash" \
  --repeat 120 --warmup 12

bash "$SOURCE_ROOT/deploy/m12_measure.sh" results/cuda-ort-10hz \
  "$NX_PYTHON" "$SOURCE_ROOT/deploy/m12_1b_perception.py" \
  "$DFINE_ONNX" "$DFINE_MANIFEST" "$SMOKE_IMAGES" results/cuda-ort-paced.json \
  --resize cuda --library deps/cuda_resize.so --library-sha256 "$cuda_hash" --paced 600
```

같은 스크립트에 `--engine`과 `--engine-sha256`을 추가하면 TensorRT 후보를 고정한다.
`--resize native`에는 같은 방식으로 `deps/native_resize.so`를 지정한다. TensorRT
후보의 threshold 대조는 [M12 image probe](m12_image_probe.py)의 `compare`를 사용한다.
M10 독립 전수는 Host의 [quality 도구](m12_1b_quality.py)에서 `stage`로 준비한다.
Host scorer의 PYTHONPATH에는 저장소 루트, `tools`, `tests/integration/perception`을 포함한다.
`--compact`로 양쪽에서 실행한 뒤 `score`로 채점한다. GT 파일은 Host에 둔다.

양쪽에서 `g++ -std=c++17 -O3 -fPIC -shared deploy/m12_zstd.cpp -lzstd -o m12_zstd.so`로
codec을 빌드한다. 보드에서 [transport 도구](m12_1b_transport.py)의 `receive`를 시작한
뒤 Host에서 `send --mode 0/1/2 --frames 3`으로 등록 trial을 지정한다. 각 모드는 새
연결로 측정한다. 복원 후 인지까지 측정할 경우 보드 venv에서 receiver를 실행하며
봉인 모델·manifest와 resize 라이브러리를 지정한다.
