# M12-0 Orin NX 환경 실측과 배포 설계

2026-12-04 KST · 소스 및 자산 기준 `ce816557` · Orin NX 단독 SIL.
M11의 **Simulation-time Functional Integration** 판정을 유지한다. M10의 wall-clock
정상 정차 수용과 NX의 native 실행·GPU 추론·폐루프는 후속 단계에 남아 있다. Thor 비교는 장비
가용 이후 진행한다. [Pre-M12 근거](../docs/test-plan/pre-m12-readiness.md) · [M11 기능 기준](../docs/test-plan/m11-functional-protocol.md)

## 보드와 런타임 실측

기존 SSH 설정으로 보드의 device tree와 설치 상태를 읽었다. CPU/GPU 및 열 수치는 CARLA와
모델 추론을 구동하기 전의 짧은 표본이다. L4T·전원 모드·네트워크 설정은 조사 전 상태로 유지했다.

| 항목 | Orin NX 확인 결과 |
| --- | --- |
| 모듈·메모리 | NVIDIA Jetson Orin NX Engineering Reference Developer Kit, 16GB급. Linux 가시 RAM 15,597MiB, 사용 990MiB·가용 14,607MiB, swap 2,047MiB 중 사용 0MiB (`free -m`). |
| CPU·전원 | aarch64 Cortex-A78AE 8코어, 코어당 1스레드, CPU 0–7 online. `nvpmodel -q` 15W, ID 2. `schedutil`, CPU 가용 클록 범위 115.2–1,984MHz. |
| OS | Ubuntu 24.04.4 LTS, kernel `6.8.12-1021-tegra`, L4T `39.2.1-20260806224157`. NVIDIA 매핑상 JetPack **7.2.1**이며 `nvidia-jetpack` metapackage는 설치 조회에 없었다. [NVIDIA JetPack Archive](https://developer.nvidia.com/embedded/jetpack-archive) |
| CUDA·GPU | CUDA Toolkit 13.2.2 패키지, nvcc 13.2.86 (`/usr/local/cuda/bin/nvcc`), CUDA Driver API 13.2. `cuInit` 성공, Orin GPU 1개, compute capability 8.7. CUDA 13 계열 runtime/cuBLAS 확인. |
| cuDNN·TensorRT | cuDNN 9.20.0.46 (runtime API 92000 및 개발 헤더), TensorRT 10.16.2.10+CUDA 13.2 (개발 패키지 및 Python import). |
| ORT·Python 인지 | 기본 Python에서 ORT import 불가, 시스템 로더와 조사한 로컬 경로에 ORT 공유 라이브러리 미발견. 따라서 ORT EP 등록·세션·모델 실추론은 미확인이다. 기본 Python의 NumPy 1.26.4, Pillow 10.2.0. |
| 도구체인 | GCC/G++ 13.3.0, CMake 3.28.3, Python 3.12.3 (`venv`, pip 설치됨), glibc 2.39, libstdc++ `6.0.33` (최대 `GLIBCXX_3.4.33`). |
| OpenSSL·Boost·vSomeIP | OpenSSL 3.0.13, Boost.System/Thread 런타임 1.83. OpenSSL Crypto·Boost의 개발 헤더/링크용 파일과 vSomeIP 패키지·공유 라이브러리·CMake config는 조사 경로에서 발견되지 않았다. |
| SocketCAN | kernel `CAN`, `CAN_RAW`, `CAN_VCAN` 모듈 파일과 `can-utils` 2023.03 확인. `mttcan` 로드, `can0` DOWN. vCAN 생성과 CAN/P05 송수신은 M12-2에서 검증한다. |
| 저장장치 | 128GB급 NVMe (119.2GiB), 루트 파일시스템 116GiB 중 79GiB 가용. |
| 현재 자원 | `tegrastats` 1초 간격 3표본에서 CPU 729–1,267MHz, GPU 사용 0%, RAM 862/15,598MB, CPU 48.53–48.97°C, GPU 47.13–47.38°C, 최고 TJ 49.97°C, VDD_IN 5.52–6.45W. GPU devfreq 별도 1회 조회 918MHz, 범위 306–918MHz. |

<a id="host-nx-network"></a>

## Host–NX 연결 실측

Host는 기존 CARLA/UE 4.26 source build와 NoDrive SDK가 있는 x86-64 Ubuntu 22.04.5 LTS
개발 PC다. CARLA 실행 파일·프로젝트와 SDK Python 3.10.12, Tk 8.6 및 X11 소켓을 확인했다.
측정은 CARLA 실행 전 이 Linux Host에서 수행했다. 양쪽 커널 경로는 next-hop gateway 없이
상대 주소로 나가는 유선 Ethernet이다. 중간 물리 스위치 유무는 확인하지 않았다.

| 항목 | Host | Orin NX |
| --- | --- | --- |
| 인터페이스 / 드라이버 | `enp0s31f6` / e1000e | `enP8p1s0` / r8168 |
| 실제 링크 / MTU | 1,000Mb/s full-duplex / 1500 (sysfs) | 1,000Mb/s full-duplex / 1500 (`ethtool`) |
| 동기화 상태 | systemd-timesyncd NTP active·synchronized, 당시 서버 대비 offset +2.079ms, jitter 7.847ms | systemd-timesyncd NTP active·synchronized, 당시 서버 대비 offset +3.758ms, jitter 3.407ms |
| Timestamp 지원 | NIC의 PHC sysfs 확인. Host의 `ethtool` 미설치로 hardware timestamp 모드 상세 미확인 | `ethtool -T`에서 software TX/RX만 지원, PHC 없음 |

| 제한 측정 | 결과 |
| --- | --- |
| Host→NX ICMP, 30회·200ms 간격 | 손실 0/30, RTT min/avg/max/mdev **0.212 / 0.553 / 0.688 / 0.094ms** |
| NX→Host ICMP, 동일 조건 | 손실 0/30, **0.289 / 0.455 / 0.572 / 0.063ms** |
| IPv4 MTU probe | Host→NX, DF + ICMP payload 1,472B, 3/3 수신 |
| TCP 단방향 Host→NX / NX→Host | 수신 기준 **934.35 / 930.60Mb/s**, 각 송신 재전송 0 |
| TCP 양방향 동시 Host→NX / NX→Host | 수신 기준 **930.79 / 784.08Mb/s**, 각 송신 재전송 0. 같은 구간의 Host→NX ICMP 25회 손실 0, RTT **2.624 / 3.374 / 4.662 / 0.569ms** |
| 4-timestamp 왕복, 부하 전 | 직접 TCP, 각 노드 monotonic 시각, 40회. NX 응답 처리 시간을 제외한 RTT min/median/max **0.449 / 0.875 / 1.079ms**. 최소 RTT 표본의 offset 구간 반폭 **0.225ms**. |

TCP는 Host iperf3 3.9와 NX 3.16, 방향당 한 스트림, 1초 워밍업을 제외한 8초의
receiver goodput이다. 동시 측정은 방향별 독립 one-shot 서버와 forward/`-R`를 같은
구간에 실행했다. RTT에는 OS 스케줄링이 포함된다. NTP의 offset 두 값을 빼서 장비 간 offset을
계산하지 않는다. 4-timestamp 표본은 해당 교환의 범위이며 장시간 drift나 부하 중 one-way
오차를 보장하는 값으로 사용하지 않는다. 주소·계정·인증 정보가 포함될 수 있는 원시 로그는
Host의 저장소 밖에 보관한다. `ping`과 `iperf3`는 양쪽에 설치되어 있고 Host NIC 상세 조사에는
`ethtool`이 필요하다. PTP를 시도할 경우 별도 `linuxptp`와 NIC·경로 검증이 필요하다.

## RGB와 Depth 전송 결정

2560×1536는 3,932,160픽셀이다. CARLA 원본의 RGB와 Depth 버퍼는 각각 4B/pixel의
BGRA이며 같은 frame의 두 plane을 10Hz로 생산한다. 다음은 프로토콜 overhead를 제외한 값이다.
[MetricScene과 Depth 계약](../docs/interfaces/metric-world-model.md)

| 표현 | 한 쌍 payload | 10Hz payload |
| --- | ---: | ---: |
| 원본 RGB BGRA + Depth BGRA | 31.457MB | **2,516.58Mb/s** (plane당 1,258.29Mb/s) |
| RGB24 + Depth24로 가역 패킹 가능한 경우 | 23.593MB | **1,887.44Mb/s** |

**현재 1GbE로는 원본 비압축 전송이 불가능하다.** 동시 TCP 전송의 Host→NX 수신량을
적용하면 raw 한 쌍의 직렬화에 약 270ms가 필요하다. 평균 10Hz 공급에도 최소 2.70배
압축이 필요하다. 첫 후보는 **RGB·Depth를 별도 길이 프레임 TCP 스트림으로 전송하고 각
plane을 채널별 수평 차분 후 독립 무손실 Zstandard 압축**하는 방식이다. 제어·Actual·센서 메타데이터와 telemetry
연결은 영상과 분리한다. 스트림 분리는 큐 간 간섭을 줄이며 같은 NIC의 대역폭을 공유한다.

Host의 M11 Metric World Model 고정 기록에서 정지/이동 각각 seed 11·29의 첫/중간/마지막
RGB·Depth 12쌍을 읽었다. 원본 SHA-256과 모든 복원의 byte 일치를 확인했다. 아래는 Host
Zstandard 1.4.8, 단일 스레드, 레벨 1의 총 압축 용량이다. 채널별 수평 차분은 매 행의
첫 값을 보존하고 나머지 값을 8bit 모듈러 차분으로 표현한다. 알파를 포함한 네 채널을 모두
복원한다. NX에는 libzstd·개발 헤더 1.5.5와 CLI가 이미 설치되어 있다.

| 원본 배열 순서 | 압축 MB/쌍 min/median/max | 최대 쌍을 10Hz로 공급할 때 | 최대 쌍의 930.79Mb/s 직렬화 |
| --- | ---: | ---: | ---: |
| BGRA 그대로 | 7.494 / 9.492 / 10.052 | 804.16Mb/s | 86.4ms |
| 4채널 분리 | 5.803 / 7.497 / 7.968 | 637.46Mb/s | 68.5ms |
| 4채널 분리 + 수평 차분 | 4.604 / 6.186 / 6.287 | 502.96Mb/s | 54.0ms |

수평 차분 후보는 이 표본에서 평균 대역폭 목표에 여유가 있었고 중앙값 쌍의 직렬화만 약
53.2ms다. 현재 1GbE는 이 후보로 10Hz 분산 기능 검증을 시작할 수 있다. 40ms wall-clock
전달 위상을 충족하려면 더 작은 가역 표현이나 더 빠른 유선 경로가 필요하다. codec/전송
동시 실행이나 CARLA·추론 부하가 있는 조건은 M12-2/3에서 다시 측정한다.

- M12-2에서 F01–F07 대표 장면의 warm/cold 압축 크기·p95/p99/max, 압축/복원 CPU와
  시간, 양쪽 방향의 작은 메시지 지연을 측정한다. 원본 payload 해시 또는 byte-for-byte
  왕복으로 두 plane을 검증한다. 영상 합계 **700Mb/s 이하**를 초기 평균 설계 목표로 두어
  약 231Mb/s의 측정 여유를 확보한다. 필요한 평균 압축비는 약 3.60배다.
- 4 physics frame 전달 위상(40ms)을 유지한다. 수용 앞에 두 원본이 준비돼야 한다.
  930.79Mb/s에서 40ms 동안 보낼 수 있는 payload의 이론 상한은 약 4.65MB/쌍이며,
  렌더 콜백·codec·추론 시간을 빼면 허용량이 더 작다. 평균 처리량과 별도로 실제 pair
  도착, 수용 시각, 다음 관측까지의 공급 공백, 원래 200ms 장면 만료를 판정한다.
- Depth의 R/G/B 24bit code를 보존한다 (`metres = 1000 × (R+256G+65536B)/16777215`).
  가역 패킹·predictor는 제거할 바이트의 재구성 및 pixel 단위 원본 일치가 입증된 경우에만
  후보로 둔다. 해상도, FOV 90°, intrinsics, x 1.6m/z 1.7m/pitch −5° extrinsics, calibration
  rev 1, 원본 frame·촬영 pose와 단위를 보존한다. 16bit metric 양자화, lossy video,
  해상도 변경 또는 RGB 전처리 결과 변경은 별도 Reference와 독립 품질 게이트가 필요하다.
- 기한을 초과할 영상은 원본 sequence와 함께 버린다. 원래 frame이 맞는 RGB/Depth만 pair로
  조립한다. 영상 작업 backlog는 stream당 최대 대기 한 frame과 한 전송으로 시작한다.
  TCP 송신·수신 버퍼도 제한하고 기한을 넘긴 in-flight frame은 해당 스트림을 리셋해 이후
  최신 pair에서 재개한다. 압축 결과와 전송/추론 지연이 기한을 만족하지 못하면 더 빠른 유선
  경로를 검토한다. 2.5GbE는 raw 평균 payload만으로도 부족하며, raw 한 쌍/40ms의 전송
  하한은 6.29Gb/s다. 실질 10GbE급 경로의 비용·지연을 그때 검증한다.

## ARM64와 모델 배포

로컬 보관본 `/d/shin/stratadrive-local/m12-reference-ce816557`의 `environment.sh`를
불러 `deploy/check_assets.py`를 실행했다. 저장소 잠금과 보관본의
`sha256sum -c SHA256SUMS` 15개가 모두 일치했다. Host의 x86-64 native ORT 1.23.2
`m11_learned_infer` 모델 load·tensor 계약도 통과했다. 다음은 보관본 기준 경로와 봉인 근거다.

| 경로 | 대상·SHA-256 |
| --- | --- |
| `perception/models/dfine-960.onnx` | D-FINE-M960 · `b865ac0f2597afd6fcb9e887ed7738e98e7690ecb4d5cebf42724a3e6b384884` |
| `perception/models.json` | 전처리·metadata · `dd96662757dd95bf04609b711bfe8e17004559651dec4f6b1eacab7f0ac71b42` |
| `planner/planner.onnx` | GRU 4202 weights · `0c449b5466233e4d139bf00eafdcabee7085894bfc45be866358c64b17e921fe` |
| `planner/native.manifest` | `M11_LEARNED_V3`, 실행 revision 4204 · `d37a2a48fc3527b1ea3c534cff57cf1aff5194bce4a54cae097df664185d41d0` |
| `training/normalization.json` · `training/model.json` | normalization 및 tensor schema · `ec02744187b73f6a95baa81e07795823966227fc46499bc609ea0b79f4114eec` · `01ed16712fe08b13a2ac3e09159db40a9f2153ac919279189990398201ac71dc` |
| `configuration/` | 카메라 calibration, localization/classical/following·차량 EV·시나리오 경로. 개별 SHA-256은 [Reference 잠금 목록](reference-assets.json)의 `configuration`에 있다. |

4204 감속 디코더는 저장소의 [learned_planner.cpp](../central/planning/learned_planner.cpp)에
있다. `ce816557`의 해당 파일 SHA-256은
`e5be0c9df0c7e92f183e14b4fbb7686236d7167dda8129d40ffd11d3b03cb424`다.
D-FINE 입력은 원본 BGRA에서 RGB 분리, Pillow bilinear 960×960, float32 NCHW /255,
원본 H/W int64를 기존 순서로 넘긴다. GRU의 tensor·normalization 및 decoder는
[Learned Planner ICD](../docs/interfaces/learned-planner.md)를 따른다.

| 목적 | M12-1 선택과 설치 조건 |
| --- | --- |
| Native core·GRU | NX GCC 13 native Release. GRU는 CPU ORT **1.23.2**를 유지하고 ARM64 배포본의 C/C++ 헤더·공유 라이브러리 또는 같은 태그의 native build를 준비한다. Python CPU wheel의 설치와 C++ SDK 준비는 별개다. `libssl-dev`의 Crypto 헤더/링크가 필요하다. `file`, `readelf`, `ldd`로 aarch64·interpreter·GLIBC/GLIBCXX·NEEDED와 실제 로더 경로를 검사한다. |
| D-FINE CUDA | Host ORT 바이너리는 x86-64다. 공식 1.23.2 GPU wheel의 Linux 배포 대상은 x86-64이며 기본 CUDA ABI는 12.8/cuDNN 9다. NX의 aarch64/CUDA 13.2에 맞는 CUDA EP를 별도 선정한다. 1.23.2의 CUDA 13.2 native 빌드를 검토하되, 성공 가능성을 전제로 하지 않는다. 설치 전 aarch64·Python 태그·CUDA 13/cuDNN 9 및 `sm_87` 지원이 확인된 공식/Jetson 배포본도 후보로 둔다. GPU ORT 버전이 다르면 별도의 런타임 pin과 출력 재검증을 남기고 GRU CPU 1.23.2는 유지한다. [ORT CUDA ABI](https://onnxruntime.ai/docs/execution-providers/CUDA-ExecutionProvider.html#requirements) · [1.23.2 GPU 파일 목록](https://pypi.org/project/onnxruntime-gpu/1.23.2/#files) |
| 전처리 Python | Python 3.12에는 NumPy 1.23.5 wheel이 없다. 정확한 pin이 필요한 경우 격리된 3.11과 ARM64 wheel을 준비한다. Python 3.12 후보는 Pillow 11.3.0과 호환 NumPy를 별도 고정하고, Host 원본으로 전처리 tensor와 모델 출력 동등성을 확인한다. `check_assets.py --perception-python`은 Host pin 3종 및 CUDA EP **등록** 검사다. 후보에서는 기본 해시 검사와 별도 런타임/동등성 게이트를 사용한다. [NumPy 1.23.5 배포 파일](https://pypi.org/project/numpy/1.23.5/#files) |
| SOME/IP·CAN | M12-2에 Host 기준과 같은 vSomeIP 3.7.6을 ARM64용으로 빌드하고 ARM64 Boost 개발 패키지를 준비한다. 필요한 component는 vSomeIP 및 adapter 빌드에서 확정한다. Target vCAN과 세션/ACK 통과 후에만 분산 ECU 경로를 수용한다. |
| 설치 경계 | ORT SDK·wheel·Python 환경과 vSomeIP는 별도 경로에 버전·해시를 고정한다. 시스템 변경이 필요한 개발 패키지는 기존 버전과 의존성 영향을 먼저 확인한다. M12-0에서는 패키지 설치·TensorRT 변환을 수행하지 않았다. |

GPU 증거는 **provider 등록 → CUDA 세션 초기화와 로드된 라이브러리 확인 → 실제 입력 추론과
ORT profiling에서 CUDA 노드 실행 확인 → Host 동등성** 순으로 남긴다. GPU 검사에서는 자동
fallback을 비활성화하고 노드별 CPU 배치도 기록한다. CPU에 남겨야 하는 연산이 있으면 대상
노드와 이유를 보고하고, 핵심 연산의 CPU fallback을 GPU 성공으로 집계하지 않는다.
TensorRT EP와 엔진 변환은 M12-4의 별도 후보이며 설치된 TensorRT 버전만으로 지원을 확정하지 않는다.

## 프로세스·소유권과 전송 경계

| 위치·프로세스 | 유일한 책임 |
| --- | --- |
| Host CARLA/NoDrive | 월드·렌더링·물리·센서/차량 dynamics. 원래 320-bin solver, frame/ticket과 GT를 생성한다. Host Plant Adapter가 유일한 tick/actuation writer다. |
| Host Plant Adapter/native plant | 차량 motion은 CARLA가 적분한다. 가상 actuator 응답, HV/접점·배터리/SOC 및 EV 정산은 Host의 단일 native plant에 둔다. 실제 wheel/work receipt를 순서대로 한 번 정산한 후 다음 stage를 허용한다. Lease 및 P05 검증을 거친 원래 Leaf Actual만 정상 CARLA apply에 사용한다. |
| Host 센서/평가·화면 | 동일 원본 RGB/Depth와 센서만 NX에 송신한다. 독립 감사·GT와 기존 기록은 Host에 둔다. 별도 reader가 실제 주행 영상, NX 검출·MetricScene·선택 궤적·차량 상태를 원본 frame과 대조해 표시한다. Viewer 및 GT는 tick·제어·승인 경로에 쓰기 권한을 갖지 않는다. |
| NX 인지 worker | D-FINE-M960 추론·원래 검출/track 계약으로 결과 제공. detector 정체가 제어 publisher를 막지 않게 별도 자원과 bounded queue를 사용한다. |
| NX Central | EKF Localization, Metric World Model, Classical/GRU Learned Planner, Safety Supervisor, Classical Controller 및 allocation/authority. 20Hz 계획, 50Hz 제어의 source·expiry를 유지한다. |
| NX Front/Rear Zone와 Leaf | 동일 보드의 Central/Front/Rear 프로세스에서 기존 vSomeIP transport를 재사용한다. 담당 Leaf의 별도 runnable이 CAN/P05를 통해 command/Actual provenance·로컬 보호를 보존한다. M12-2의 첫 통합에서 기존 로컬 경로를 재사용해 동일 결과를 확인한 뒤, 같은 typed owner를 Target 전용 vCAN에 연결하여 분산 경로를 통과시킨다. Leaf는 actuator를 판단하고 센서 응답을 원래 Actual로 보고한다. |

M12-2에서 `FunctionalRig`에 결합된 plant/ECU의 경계부터 추출한다. `m7_1o_run.py`의
세션 준비·종료, `m7_1q_probe.py`의 원본 capture/receipt, `planner_fixture`의
입력 수용과 기존 typed owner를 재사용한다. 네트워크 양끝은 배포용 서비스로 실행하며
stdin·Host 파일·fd·공유 ABI3는 기존 Host 시험 적용 범위에서 사용한다. Host에서 NX로는
물리 센서와 장면 원본을, NX에서 Host로는 Leaf actuator demand와 Central이 검증한 원본
P05 Actual/승인 증거 및 telemetry를 보낸다. Host plant 센서와 원래 응답을 다시 NX Leaf에
보내고, 명령·demand·응답·Actual·apply·work를 frame/ticket/부모 lineage로 대조한다.
Plant 센서·가용력과 NX 명령의 주기·정착 순서는 기존 물리 step과 ACK를 따라 교차 검증한다.
[CARLA plant ICD](../docs/interfaces/carla-plant-adapter.md) · [SOME/IP Host 실증](../docs/test-plan/evidence/m5_someip_rear_adapter/README.md)

| 연결 | 전송과 검증 |
| --- | --- |
| 센서 입력 | Host→NX RGB/Depth 각각 길이 프레임 TCP, 별도 저용량 lane에 GNSS·IMU·wheel 등 plant 센서. 개별 source/시각을 보존하고 단일 capture ID로 올바른 pair를 묶는다. 정해진 schema/단위·stride·codec·최대 길이와 payload 무결성을 검증한다. |
| 제어·Actual·물리 peer | 우선 독립 양방향 길이 프레임 TCP 연결에 INIT/ACK, heartbeat, authority, actuator demand, 원래 P05 Actual, plant receipt와 정착 ACK를 운반한다. 제어 큐는 bounded로 두고 backpressure와 send/receive deadline을 검사한다. 기존 CAN/P05 raw 및 원천 freshness를 적용하고 TCP 재전송으로 expiry를 갱신하지 않는다. |
| Telemetry | 별도 저우선 TCP publisher, 최신 overlay용 bounded queue. 검출·scene·plan·제어·상태·감사 ID를 전달한다. 감사와 화면은 원래 sample identity에 join하고 viewer 정체가 지연을 전파하지 않게 한다. |

각 wire envelope에 version·길이·유형·run/session/plant epoch·source ID/epoch/sequence·원래
acquisition/oldest dependency·clock ID·expiry·frame/ticket/parent lineage·validity/reason을
둔다. 명령·Actual은 원래 authority (lease, release, credit, mask 및 증거)를 유지한다.
초기 handshake에서 양쪽 peer, profile/model hash, calibration, actor/generation, clock
version을 바인딩한다. 양방향 인증 및 장비별 주소·설정은 배포 환경에서 제공한다.
늦은·중복·역행·이전 epoch은 적용 전 거부한다. 영상/pose 부족 시 입력 무효와 기존
Supervisor/timeout, 제어/Actual 단절 시 기존 장치 보호와 Host writer gate에 연결한다.
원래 LocalProtection Actual을 검증해 쓸 수 있을 때 그 경로로 실제 제동을 관찰한다.
검증 가능한 적용 권한이 끊기면 Host는 기존 latch·pause로 후속 physics stage를 막고
완료된 work를 한 번 정산한다. Pause와 로컬 latch는 물리적 제동·정차 성공과 별도로 기록한다.
재접속은 INIT·8-role ACK·ZeroOff·새 권한을 다시 검증한 뒤에만 허용하고, 이전 큐를
폐기한다. 종료는 보호 상태/정상 stop handoff를 확인하고 입출력을 차단한 후 소유한
프로세스를 종료한다. 강제 종료 시 최종 기록에 원인과 미완료 work를 표시한다.

### Clock domain과 시간 동기화

- CARLA frame/simulation time은 10ms 물리, 캡처·4-frame 전달 배리어, replay의 clock이다.
  벽시계 스케줄링·로컬 watchdog은 각 장비의 `CLOCK_MONOTONIC`을 쓰고 boot/process
  epoch를 붙인다. NTP로 맞춘 `CLOCK_REALTIME`은 사람용 기록과 run 상관에 쓴다.
- 원래 capture/expiry는 해당 도메인 값 그대로 운반한다. Host TX `a1`/RX `a4`와
  NX RX `b2`/TX `b3`를 교환해 NX−Host offset을 `[b3−a4, b2−a1]`로 묶는다.
  낮은 RTT 표본과 주기별 drift를 사용하고 측정·스케줄링 오차, 마지막 교환 이후 drift를
  더해 시간에 따른 불확실도와 bridge version을 기록한다. 두 장비의 monotonic 값을 직접
  빼서 편도 지연으로 쓰지 않는다.
- 측정 오차를 포함한 편도 구간과 동일 장비 stage latency를 모두 기록한다. 예를 들어
  Host expiry를 NX로 평가할 때 offset 하한을 사용하여 만료를 가장 이른 가능 시간으로
  해석하고, source age는 늦어질 수 있는 최대값을 적용한다. 동기화 상실, epoch 변경,
  오차 범위 초과 시 신규 원격 normal authority는 보류한다.
- NX NIC의 hardware timestamp 경로가 없으므로 초기 구성은 기존 NTP와 애플리케이션
  clock bridge다. M12-2에서 무부하·영상/화면 부하·재시작으로 오차 상한을 실측한다.
  초기 bridge 목표는 확장 불확실도 **≤1ms**이며 원래 clock/expiry/제어의 시간 예산을
  충족한 경우에만 실시간 결과를 수용한다. 필요한 경우 software PTP 측정 또는 양쪽 NIC와
  스위치의 hardware timestamp/PTP 가용성을 검증한다. 기존 같은-kernel `M7MONO01`
  승인 경로는 Host 내부에 두고 원격 clock ID와 혼용하지 않는다.

## M12 단계별 구현과 종료 기준

| 단계 | 작업 | 종료 기준 |
| --- | --- | --- |
| **M12-0** 환경·설계 | NX 읽기 전용 조사, 제한 TCP/clock 실측, 봉인 자산 검사, 배포/clock/대역폭 결정 | 실측 범위, 미검증 항목, 후보와 다음 검증을 문서화해 main에 반영한다. |
| **M12-1** ARM64 native + 모델 | 최소 소스와 76MiB급 검증 자산, NX Release core, GRU ORT CPU 1.23.2, D-FINE CUDA 후보 검증 | ARM64·링커·버전/해시·I/O 계약 확인. 봉인 표본에서 GRU 4202+4204 raw/adjusted/decision 동등성 및 기존 허용오차 충족, D-FINE 전처리·출력·postprocess를 Host와 독립 비교하고 실제 CUDA 실행 증명. 후보 미충족 시 해당 항목 OPEN. |
| **M12-2** 분산 폐루프 | 단일 writer/plant, peer handshake·clock bridge, 영상 lossless와 작은 메시지, SOME/IP·vCAN/P05, 시각화 | 초기화와 최소 F01·F04를 시뮬레이션 시간에서 완료하고 byte 일치, 원래 P05/Actual/solver·EV 계보, 준비·정상 종료, 만료·단절·새 INIT를 양 끝에서 감사한다. 영상 압축/전송 및 clock 오차의 p95/p99/max를 확인한다. |
| **M12-3** 동일 Reference 실측 | 기존 2K·10Hz, 4-frame 위상, 10ms/20Hz/50Hz, 같은 seed·시나리오로 1배속 목표 시험. GUI OFF/ON을 각각 기록 | M11 F01–F07 기준과 비교해 각각 pass/fail, 시뮬레이션/벽시계 비, end-to-end 분포, throughput 및 정체, CPU/GPU·열·전원, 누락/expiry/실패·정산을 기록한다. 타이밍 미달도 원인과 증거를 남기는 실측 종료이며 실시간 수용은 M12-5에서 한다. |
| **M12-4** 병목별 최적화 | 계측에 따라 codec·복사·큐·스레드 또는 TensorRT/정밀도 후보. 동일 입력을 사용해 한 변인씩 대조 | 기준 대비 p95/p99·공급 공백·deadline 개선을 확인하고 해시/출력 동등성 또는 별도 합의한 품질 게이트, 기존 기능/안전 지표를 충족한다. 채택 후보와 롤백 기준을 기록한다. 15–20km/h·더 높은 영상 Hz는 동일 Reference 이후 별도 후보로 관리한다. |
| **M12-5** 실시간·고장 수용 | 고정 Reference로 정상·AI timeout/invalid·양쪽 후보 실패·센서/제어 단절·clock 불확실·재가입·열부하를 실제 wall-clock에서 검증 | F01–F07을 기존 기준과 각 조건의 독립 반복으로 충족. M10 정상 접근에서 첫 요청 뒤 ≤230ms 실제 정상 제동, 최초 영상 만료를 넘긴 연속 정상 제동, 물리 정차·60ms 확인·StopLease/ACK 인계·원래 BMS HV-off·Complete를 같은 조건에서 2회 재현한다. 늦은 normal 적용 0건, 독립 P05/Actual/solver/EV 감사 통과. 보호 정차, 독립 safety timeout, 재가입 및 동시 부하 결과를 별도 보고한다. |

wall-clock 측정에서는 M10의 100ms 인지 처리 목표와 200ms 장면 만료, 기존 release·owner
deadline을 따로 기록한다. 고정 짧은 시험을 통과한 구성은 같은 Reference의 5분 실행으로
큐 증가·열과 clock drift를 확인한다. 독립 로그에서 원본 만료 이후의 명령, 적용 및 정산
오류를 세고 기한을 늘리거나 시뮬레이션 시간을 늦춰 실시간 통과로 처리하지 않는다.
[기존 wall-clock 측정 이력](../docs/archive/m10-wall-clock-history.md)

화면 확인은 Host 데스크톱의 [STOP30 실제 Live View](../docs/carla-guide.md#주행-영상-보기)
(`bash tools/carla/view_stop30.sh`)를 선행 smoke 경로로 쓴다. M12 폐루프에서는 같은
Host renderer에 비차단 화면/overlay reader를 붙인다. GUI OFF에도 Reference RGB/Depth
렌더링과 GT 기록을 유지하고, GUI ON에서만 화면과 표시용 overlay의 추가 비용을 포함한다.
별도 chase camera를 추가할 경우 그 렌더 부하를 명시한다. M12-0에서는 데스크톱 화면·NX
폐루프를 실행하지 않았다. [계측 기준](../benchmark/README.md) · [M10 이관 기준](../docs/test-plan/evidence/m10_stop_closeout_v1/README.md)

### M12-1 착수 순서

1. Host에서 `ce816557` 기준 필요한 소스·CMake·profile과 manifest의 자산만 staging한다.
   새 배포 디렉터리와 실행 ID를 사용한다. 전체 Git working tree/evidence/LFS 기록이나 학습
   데이터셋을 NX로 복사할 필요가 없다. 자산 SHA-256과 소스 revision을 양쪽에서 기록한다.
2. NX에서 순수 core를 native로 빌드한다. 기존 `arm64-core` preset은 Host cross-build
   대조에 사용한다. 이어서 ARM64 ORT 1.23.2 SDK와 OpenSSL Crypto 개발 파일이 준비되면
   기존 standalone GRU 검증 실행기를 같은 Release 설정으로 빌드한다.

   ```sh
   cmake -S . -B build/nx-core -DCMAKE_BUILD_TYPE=Release -DBUILD_TESTING=OFF
   cmake --build build/nx-core --target stratadrive_runtime

   cmake -S . -B build/nx-gru -DCMAKE_BUILD_TYPE=Release -DBUILD_TESTING=OFF \
     -DSTRATADRIVE_M7_HOST_HARNESS=ON -DSTRATADRIVE_LEARNED_PLANNER_ORT=ON \
     -DSTRATADRIVE_ORT_ROOT="$STRATADRIVE_ORT_ROOT"
   cmake --build build/nx-gru --target m11_learned_infer
   ```

3. NX staging에 맞는 `STRATADRIVE_{PERCEPTION,PLANNER,TRAINING}_DIR`을 지정하고, 전송 전후
   [자산 검사](README.md#reference-자산)를 실행한다. `--native-infer`로 model load와
   schema를 확인하고, 고정 표본의 실제 입출력은 별도로 Host 결과와 비교한다.
   D-FINE CUDA 런타임 후보는 세션·GPU node 실행·숫자 및 후처리 결과까지 확인한다.
4. 모델·실행 파일·런타임 해시, compiler·라이브러리·provider, 입력/출력 동등성·실행 명령,
   peak RSS·온도와 실패 원인을 남긴다. 소스와 작은 요약만 공유하고 원본과 장비 접속 설정은
   외부에 보관한다.
