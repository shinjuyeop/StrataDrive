# M12-1 Orin NX native 실행 및 AI 배포

2026-12-04 KST · 소스 기준 `c4ec3874`와 이 변경의 진단 도구 · Orin NX 16GB/15W.
ARM64 차량 SW, GRU, D-FINE CUDA 실행 및 선정한 Host 입력의 동등성이 확인됐다.
**D-FINE의 100ms 처리 목표는 미달**했다. M11의 Simulation-time Functional Integration과
M10 wall-clock 정상 정차의 기존 판정을 유지한다.
[M12-0 환경·설계](m12-0-orin-nx.md) · [M11 기능 기준](../docs/test-plan/m11-functional-protocol.md)

## 배포 및 설치

NX의 실제 프로젝트 경로는 `~/stratadrive/m12-1-c4ec3874`다. 아래에 `src`, `reference`,
`deps`, `build`, `inputs`, `results`를 두었다. Host의 원본 및 계측은
`build/m12-1-host`와 기존 외부 보관 경로에 남겼다. 전송한 기준 소스는 약 24MB,
봉인 자산은 76MiB다. 검증 입력은 약 339MiB로, 대부분은 선정한 원본 RGB 51장의
압축 사본이다. 최종 NVMe 가용 공간은 약 78GiB였다. Git 이력과 evidence 없이 ARM64를 구성했다. NX의 장비 설정과
시스템 패키지는 조사 전과 동일하다.

| 구성 | 설치·검증 |
| --- | --- |
| 플랫폼 | Ubuntu 24.04.4 / L4T 39.2.1 / JetPack 7.2.1, GCC 13.3.0, CMake 3.28.3, Ninja, CUDA 13.2.86, cuDNN 9.20.0.46. 15W mode ID 2. |
| GRU C++ | 공식 PyPI의 ARM64 CPython 3.12 **CPU ORT 1.23.2** wheel에서 `libonnxruntime.so.1.23.2`를 추출했다. Host에서 사용한 동일 버전의 공식 C/C++ 헤더 다섯 개를 해시 검증해 조합했다. Python wheel은 ARM64 C++ 라이브러리 제공에 사용했다. [CPU 배포 파일](https://pypi.org/project/onnxruntime/1.23.2/#files) |
| OpenSSL·테스트 | 설치된 시스템 Crypto는 3.0.13 Ubuntu 3.11이었다. 동일 revision의 개발 deb가 활성 저장소에 없어서 Ubuntu 3.18의 runtime과 dev ARM64 deb를 프로젝트 경로에만 추출했다. GoogleTest 1.11.0은 Host의 Ubuntu `1.11.0-3` 소스를 가져와 NX에서 빌드했다. |
| D-FINE | 공식 PyPI ARM64 CPython 3.12 manylinux 2.34 **GPU ORT 1.32.0**을 별도 venv에 설치했다. `readelf`·`ldd`로 CUDA 13 runtime/CUBLAS 의존성과 해결을 확인했고, 실행 중 시스템 cuDNN 9.20 라이브러리 매핑도 확인했다. CUDA/SM 8.7 호환성은 보드 실추론으로 입증됐다. 컨테이너, ORT 소스 빌드, TensorRT 엔진은 필요하지 않았다. [ORT 1.32.0 배포 파일](https://pypi.org/project/onnxruntime-gpu/1.32.0/#files) · [CUDA EP ABI](https://onnxruntime.ai/docs/execution-providers/CUDA-ExecutionProvider.html#requirements) |
| Python | NX Python 3.12.3, NumPy 1.26.4, Pillow 11.3.0, OpenCV Headless 4.11.0.86. Host CUDA ORT 1.23.2 / NumPy 1.23.5 / Pillow 11.3.0을 대조했다. NumPy 1.23.5는 NX Python 3.12 빌드가 없어 버전을 바꾸고 tensor 해시로 검증했다. [설치 스크립트와 pin](m12_build_nx.sh) |

`reference/SHA256SUMS` 15개와 [저장소 잠금 목록](reference-assets.json)은 전송 전후
모두 일치했다. D-FINE 및 4202 가중치·4204 manifest·normalization·tensor schema·
calibration·profile을 재봉인할 필요가 없었다. 이 변경의 C++ 계측은 replay에서만
활성화하며 기존 계획기와 안전 로직은 그대로 실행한다.

## ARM64 차량 SW

NX GCC Release로 `stratadrive_runtime` 및 `actuator_demo`를 native 빌드했다.
`readelf`와 `file`은 ARM aarch64 ELF와 `/lib/ld-linux-aarch64.so.1`을 확인했다.
실행 시 glibc/libstdc++는 보드 것을 사용했고, GRU는 프로젝트 안의 arm64
`libonnxruntime.so.1`과 `libcrypto.so.3`을 로드했다. 빌드한 차량 예제의 최대
요구 symbol은 GLIBC 2.38, GLIBCXX 3.4.32로 보드 ABI가 충족한다.

`actuator_demo ev-power normal`의 BMS·Drive·Power·접점/충전 경로를 실행했다.
15개 테스트 바이너리에서 **415/415**가 통과했다. 여기에는 ORT 활성 CARLA native fixture
43개와 wheel/wall fixture 48개가 포함된다. Central 배분/차량 조정, Zone Front/Rear
gateway, Leaf·Controller, Localization 5개, MetricScene 7개, Classical Planner 및
Supervisor, CAN codec와 E2E P05 11개를 포함했다. 실제 CARLA·동작 프로세스 연결과
SOME/IP/vCAN 송수신은 M12-2에서 검증한다. Host의 ORT OFF replay 빌드와 관련
Python 회귀 26개도 통과했다.

## GRU 4202 + 4204

M11-4의 봉인 `evaluation-samples.npz` SHA-256
`7993c7d4a9997e143ae76a8342b69d8b88fd23f0a82919d41e799b0e7905886f`
를 확인한 뒤 기존 tensor 순서로 독립 표본 2,851개와 경계 6개를 패킹했다.
입력 요소와 mask를 FP32로 전달했고 모델에 포함된 정규화는 가중치와 함께 고정했다. 패킹한 입력의 SHA-256은
`79826fb95051832abff8f070bbf4444279730183f29645975cf00e9d418b27ac`이며 NX와 일치했다.
NX의 모델 load·입출력 계약을 통과했고, 3회 전체 반복의 Host 최대 절대차는 모두
**9.54×10⁻⁷** (기존 상한 **10⁻⁴**), status 변화는 0이었다.
[독립 표본·정규화 근거](../docs/test-plan/evidence/m11_learned_v1/README.md)

| F04 Seed | 시각·상태·게이트 변화 | feature 최대 절대차 | raw / adjusted / following 최대 절대차 |
| --- | ---: | ---: | ---: |
| 11 | 0/416 | 0 | 7.15×10⁻⁷ / 3.61×10⁻⁷ / 2.84×10⁻¹⁴ |
| 29 | 0/416 | 0 | 7.15×10⁻⁷ / 5.50×10⁻⁷ / 2.84×10⁻¹⁴ |

각 seed에서 원본 기록 및 Host native와 같은 warmup 11회, 승인 405회를 얻었다.
`raw`에는 원본 21점 궤적·목표 속도·risk가, `adjusted`에는 4204 감속 후 21점과
속도가 포함된다. `following`에는 pace, 정지 한계와 비교 goal 값이 포함된다.
별도 Supervisor 재생은 캡처된 release snapshot을 수용 시각에서 검사해 양쪽 각
Classical 13회·Learned 403회·보호 0회를 얻었다. 이 비교의 단위는 416개 계획 release다.
기존 50Hz Controller의 실제 권한 기록과 별도로 관리한다.

Timeout, 늦은 수용, stale scene, 잘못된 epoch/clock, 모델 없음 주입은 각각 기존 원인
status를 관측했고 새 Learned 승인 0건이었다. 원인에 따른 기한 및 worker 상태 분모를
보존했다. 로컬 `m7_functional_test`에서 Classical fallback, 복귀와 protection latch도
확인했다. [F04 원본과 4204 기준](../docs/test-plan/evidence/m11_following_v1/README.md)

## D-FINE-M960 CUDA

Host FP32 전처리와 threshold를 유지했다. CUDA EP를 명시하고 CPU EP fallback을
비활성화했으며 TF32 0, 기존 BASIC 그래프 최적화, cuDNN HEURISTIC을 유지했다.
기존 `PinnedNativeBackend.infer()`의 실제 입력·출력도 확인했다. CUDA 등록 뒤
실제 2K 원본에서 세션을 열어 프로파일의 CUDA 노드 실행을 관측했다.
`get_available_providers()`의 CPU 항목은 런타임 등록 목록이며 해당 추론의
실행 노드 수를 뜻하지 않는다.

| 비교 | 결과 |
| --- | --- |
| 준비 표본 | F04 seed 29 RGB 3장, 최종 검출 3/3 일치. |
| 독립 확대 표본 | M11-4 independent CARLA 16 episode의 첫·중간·마지막 RGB 각 1장, 총 48장. 최종 36개 모두 프레임별 수와 클래스 일치 (person 24, car 12), 최대 박스 차 **0.000366px**, confidence 차 **7.75×10⁻⁷**. 사전에 적용한 대조 허용치 0.05px·10⁻⁴에 통과했다. 기존 기록의 Host 재실행도 최대 0.000244px·1.79×10⁻⁷로 대조됐다. |
| 전처리 | 두 표본군의 원본 BGRA, 변환 RGB, 960×960 FP32 NCHW tensor 해시가 일치했다. 원본 크기 입력은 int64 `[[2560,1536]]`였다. |
| Raw 300개 query | 확대 표본의 동일 순위에서 클래스가 다른 항목 22개. 해당 최대 confidence 0.1714로 공통 0.35 검증 floor 아래다. 순위 비교 최대 box 1,155.82px·score 0.000328은 각 순위가 다른 검출을 가리킬 수 있음을 포함한다. 최종 판정은 고정 후처리 결과의 클래스별 대응 및 개수에 근거한다. |

다른 네 지원 클래스는 이번 독립 표본의 최종 검출에 포함되지 않았다. 전체 M10 품질 세트와
연속 영상의 tracking·MetricScene 검증은 분산 Reference 실행에 남긴다.

## 15W 성능

Host는 RTX 3090/ORT 1.23.2다. 같은 고정 F04 RGB 세 장을 번갈아 사용, 준비 12회 뒤
180회를 같은 방식으로 측정했다. 압축 입력 읽기·SHA·디스크 I/O와 프로파일링은
warm latency에서 제외했다. GRU 독립은 3회 반복, 아래는 첫 반복의 준비 10회를
제외했다. 세션 cold는 ORT 세션 생성 및 최초 실제 프레임의 단계와 분리해 기록했다.

| 구간 (ms) | Host 평균 / p50 / p95 / p99 / 최대 | NX 단독 평균 / p50 / p95 / p99 / 최대 | NX GRU 20Hz 동시 평균 / p50 / p95 / p99 / 최대 |
| --- | --- | --- | --- |
| D-FINE BGRA→RGB | 13.95 / 13.90 / 14.46 / 14.63 / 14.77 | 33.96 / 31.88 / 39.67 / 40.20 / 41.29 | 32.01 / 31.49 / 38.02 / 38.47 / 40.08 |
| D-FINE resize·tensor | 32.45 / 32.14 / 33.92 / 36.18 / 38.07 | 57.78 / 56.93 / 60.34 / 60.46 / 72.84 | 56.46 / 56.23 / 58.76 / 60.00 / 60.69 |
| D-FINE 추론 | 20.12 / 20.11 / 20.19 / 20.33 / 20.55 | 195.86 / 195.88 / 196.33 / 196.46 / 197.07 | 195.76 / 195.76 / 196.23 / 196.49 / 196.91 |
| D-FINE 후처리 | 0.343 / 0.339 / 0.377 / 0.398 / 0.421 | 1.072 / 0.936 / 1.988 / 2.132 / 2.174 | 0.945 / 0.927 / 0.986 / 1.336 / 2.070 |
| **D-FINE 합계** | **66.87 / 66.67 / 68.78 / 70.60 / 73.58** | **288.67 / 285.69 / 297.02 / 297.98 / 307.87** | **285.16 / 284.40 / 293.77 / 295.39 / 297.73** |
| GRU 독립 추론 | 0.317 / 0.314 / 0.346 / 0.355 / 0.474 | 0.817 / 0.810 / 0.844 / 0.888 / 0.940 | 1.615 / 1.589 / 2.343 / 2.605 / 2.910 |
| GRU F04 추론, 두 seed | 0.360 / 0.360 / 0.386 / 0.416 / 0.552 | 2.041 / 2.167 / 2.217 / 2.328 / 3.446 | 미측정 |
| F04 4204 decoder, 두 seed | 0.0054 / 0.0038 / 0.0197 / 0.0257 / 0.0298 | 0.0213 / 0.0221 / 0.0233 / 0.0238 / 0.0711 | 미측정 |

D-FINE 세션 생성 및 첫 원본 전체 처리의 단독 값은 Host 494/343ms, NX 721/722ms였다.
최종 보드 smoke 프로파일에서 실제 입력의 CUDA 노드 이벤트 **4,816건**, CPU 노드
**0건**을 확인했다. GPU wheel의 plugin-EP 검색 경고 뒤 legacy CUDA 세션과 CUDA kernel
기록이 정상 확인됐다. GRU의 5개 프로세스 시작부터 모델 load까지 중앙값은 Host 54.2ms,
NX 147.6ms였다. 각 3회 반복의 독립 GRU p95는 Host 0.346~0.355ms, NX
0.833~0.849ms였다. 동시 열은 51.33초의 D-FINE 전체 측정 구간과 실제 겹친 GRU 1,027회다.
GRU pacer 1,400회는 입력 간격 p95 50.19ms, 최대 52.65ms로 실행됐다.
동시 GRU는 20Hz로 공급한 독립 입력의 추론이고 4204 decoder는 F04 재생에서 별도 계측했다.

| NX 자원 | GRU 단독 | D-FINE 단독 | 동시 시험 전체 |
| --- | ---: | ---: | ---: |
| CPU 전체 코어 평균 점유율 / 관측 CPU 클록 | 13.62% / 729–1,984MHz | 9.53% / 729–1,984MHz | 8.52% / 729–1,984MHz |
| GPU 사용 평균 / 최대 | 0 / 0% | 63.35 / 99% | 52.84 / 99% |
| 시스템 RAM 최대 (`tegrastats` 표기) | 1,589MB | 2,459MB | 2,657MB |
| 최대 CPU / GPU 온도 | 60.47 / 58.22°C | 67.16 / 68.34°C | 70.22 / 71.25°C |
| VDD_IN 평균 / 최대 | 7.36 / 7.72W | 16.39 / 18.06W | 14.78 / 18.10W |

VDD_IN은 보드 입력의 순간 실측이다. 각 실행 내내 15W 전원 설정을 유지했다. 평균 GPU
사용과 보드 전력은 준비·종료 및 동시 시험의 GRU tail을 포함한다. 활성 동시 시험의
별도 9초 sysfs 표본에서 GPU 클록 918MHz, thermal alert 0을 기록했다. 세 시험 종료 때
cpu/gpu thermal alert는 0이었다. 전체 구간의 하드웨어 제한 이벤트 카운터는 확보하지 못했다.
D-FINE 최대 프로세스 RSS는 단독 1,762MiB, 동시 1,777MiB, GRU native 자식 최대
42.3MiB였다. D-FINE 단독 실행 끝의 `cudaMemGetInfo`는 공유 디바이스 메모리
12.51GiB free / 15.23GiB total이었다. 이 값은 장치 전체이며 프로세스별 GPU 할당량은
미측정이다.

NX D-FINE의 평균 직렬 처리량은 **약 3.46장/s**, 준비 후 100ms 안에 완료된 프레임은
**0/180**이었다. GPU 추론 p95 **196.33ms**가 처리 시간의 가장 큰 부분이며, 채널 변환과
resize·tensor도 각각 p95 39.67ms와 60.34ms다. 현재 GPU FP32 후보의 정확도는 기능 재생
경로에 쓸 수 있다. 2K·10Hz 1배속에서는 전송·렌더 지연을 더하기 전부터 성능 목표를
벗어난다. M12-2의 원본 기한과 freshness 보호는 기존 값으로 시험한다.

## 추가 네트워크 진단

M11의 정지 1쌍·이동 2쌍을 1GbE로 보내고 NX에서 Zstandard와 채널별 수평 차분을
복원했다. 원본 SHA-256으로 RGB·Depth **6/6**의 byte 일치를 확인했다. 이 실험은
압축 작업을 먼저 끝내고 임시 TCP 연결로 한 plane씩 보내며 복원·해시 ACK를 기다렸다.
실험 코드는 Host `build/m12-1-host/zstd_socket_probe.py`, 원시 결과는 같은 디렉터리의
`zstd-socket-results.json`에 있다.

| 구간 | RGB 3장 | Depth 3장 |
| --- | ---: | ---: |
| 압축 크기 | 5.16–5.22MB | 1.01–1.13MB |
| NX TCP payload 읽기 | 88.75–110.65ms | 16.66–18.79ms |
| NX Zstd CLI 복원 | 51.02–57.72ms | 22.67–31.82ms |
| NX Python/NumPy 수평 역차분·BGRA 재배열 | 161.21–163.44ms | 145.15–150.00ms |
| Host 송신 → NX 해시 확인 ACK (Host 시계) | 316.87–347.02ms | 198.62–213.56ms |

Python/CLI prototype 복원은 M12-2의 40ms 위상에 사용할 성능에 미달한다. libzstd native
in-memory 경로와 복사·차분을 계측하고 링크·codec·추론 지연을 따로 확인해야 한다.
M12-2 배포용 wire, vSomeIP 3.7.6/Boost 빌드 및 vCAN 연결은 후속 산출물이다.

## 게이트와 재현

| 종료 기준 | 판정 |
| --- | --- |
| 선별 배포, 자산 해시, ARM64 Release와 런타임 smoke | **PASS** · 415/415, ARM64 ELF/loader 및 의존성 확인 |
| GRU 독립·F04 동등성 | **PASS** · 수치·시각·계획 승인·Supervisor 선택, 고장 신규 승인 0건 |
| D-FINE GPU 실행 | **PASS** · CUDA 세션, 실제 원본 추론·CUDA node 4,816건·fallback 0건 |
| D-FINE 전처리와 최종 검출 동등성 | **PASS** · 선언한 3장 + 48장 범위. Raw query 순위 차이와 평가 클래스 범위를 기록했다. |
| 성능 실측 및 반복 | **PASS** · 고정 15W 단독·동시 측정. **100ms/10Hz 후보 목표 FAIL** |
| M12-2 전체 폐루프 및 M10 정상 정차 이관 | **OPEN** · 원래 4-frame 위상·만료·권한·Actual/EV 정산, shutdown/재가입 및 GUI ON/OFF다. |

Host 저장소 루트에서 확인된 SSH 대상 별칭을 `NX_SSH_TARGET`에 지정한다.
새 RUN ID를 사용하고, Host의 ORT 1.23.2 헤더 및 GoogleTest 1.11.0 소스 경로를 전달한다.
스테이징 스크립트는 원격의 같은 RUN ID가 이미 있으면 중단한다.

```sh
reference=/d/shin/stratadrive-local/m12-reference-ce816557
run_id=m12-1-reproduce
bash deploy/m12_stage_nx.sh "$NX_SSH_TARGET" "$run_id" HEAD "$reference" \
  build/m11-learned/ort/include /usr/src/googletest

export PYTHONPATH=.:tests/integration/carla
build/m10-training-v1/venv/bin/python deploy/m12_verify_gru.py stage \
  build/pre-m12/parity/evaluation-samples.npz /e/StrataDrive-m11-5-following build/m12-gru-inputs
build/m10-perception/cuda-venv/bin/python deploy/m12_image_probe.py stage \
  build/m12-rgb-inputs /e/StrataDrive-m11-5-following/f04-29-4204/trial --frames 3
tar -C build -cf - m12-gru-inputs m12-rgb-inputs | \
  ssh "$NX_SSH_TARGET" "tar -xf - -C \$HOME/stratadrive/$run_id/inputs"
```

NX의 staging 디렉터리에서 다음을 실행한다. GPU profile과 성능 시험은 로그 prefix와 출력
경로를 각각 사용한다. 확대 평가에서는 Host `stage`에 독립 16개 `evaluation-*/trial`을 준다.
Host 비교는 같은 입력과 최신 replay 소스를 x86-64 Release로 빌드해 실행하고, 이미지
옵션은 `--ort 1.23.2`를 사용한다. 정량 비교 명령은 두 Python 도구의 `compare --help`에 있다.

```sh
bash src/deploy/m12_build_nx.sh 3
export PYTHONPATH=src
bash src/deploy/m12_measure.sh results/gru \
  deps/perception/bin/python src/deploy/m12_verify_gru.py run \
  build/native reference/planner/native.manifest inputs/m12-gru-inputs results/gru-native

deps/perception/bin/python src/deploy/m12_image_probe.py run \
  reference/perception/models/dfine-960.onnx reference/perception/models.json \
  inputs/m12-rgb-inputs results/cuda-profile.json --ort 1.32.0 --profile

bash src/deploy/m12_measure.sh results/cuda \
  deps/perception/bin/python src/deploy/m12_image_probe.py run \
  reference/perception/models/dfine-960.onnx reference/perception/models.json \
  inputs/m12-rgb-inputs results/cuda-warm.json --ort 1.32.0 --repeat 180 --warmup 12
```

M12-2는 저장된 byte·계보를 쓰는 simulation-time 폐루프부터 연결한다. Host 단일 물리
writer와 NX Central/Zone/Leaf, 분리된 센서·제어·Actual 연결, clock bridge·초기화·
단절 보호를 단계별로 확인한다. 현재 15W D-FINE과 Python codec prototype의 실측을
초기 병목으로 등록하며, 10Hz 성능 수용은 개선 후보의 동등성과 부하 중 기한을 실측한 뒤
판정한다. [M12-0 배치와 게이트](m12-0-orin-nx.md#m12-단계별-구현과-종료-기준)
