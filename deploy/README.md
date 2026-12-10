# M12 Orin NX 실행 준비

최신 저속 Runtime의 시간 요구 분류, 동일 실행물 비교 및 부분 수용 범위는 [M12 저속 통합 Runtime 시간 계약 재검토](m12-runtime-qualification.md)를 따른다.

Orin NX 저속 비영상 wall-clock 개발 계측은 RB1에서 시작했다. 기록 프로파일 선택, 기준 원본 재생, 보드 시험의 조건과 복원 절차는 [Runtime 재기준화](m12-runtime-rebaseline.md)에서 관리한다. M12-4에서는 필수 wire 쓰기 지연과 정차 후 Front 실행 누락을 확인했다. 사전 할당 후보의 첫 독립 인수는 실패했다. [M12-4 시험 조건과 결과](m12-4-runtime.md)

기준은 `962d2c3e`의 2K·10Hz Reference와 M11 simulation-time 기능 판정이다.
M12-0 환경·배포 설계에 이어 M12-1 ARM64 native, GRU 및 D-FINE CUDA 실행을 검증했다.
M12-1C에서 실제 CARLA 센서와 1GbE 전송을 비교했다. Nano와 Small의 NX 인지
p95는 100ms 이내였으며, 960×576 무손실 전송은 시험 장면에서 40ms 이내였다.
기존 독립 검출 품질 게이트를 적용해 승인된 실시간 프로파일은 없다. M12-2에서는
원본 2K·10Hz CUDA+ORT를 NX에서 실행하고 Host CARLA의 단일 plant와 연결했다.
F01·F04 simulation-time 주행과 정산을 통과했다.
M12-2B에서 Host 원장으로 실제 CARLA 단절 뒤 완료 work 200/200을 정산했다.
후속 작업에서 물리 하위구간별 Plant RPC를 simulation-time 스트림으로
교체하고, ARM64 SocketCAN과 M960 active 결과를 실제 CARLA에 연결했다.
후속 종료 검증에서 1ms Actuation 위상을 복구하고 전체 링크 상실 뒤
Host 단독 물리 제동과 정산을 확인했다. 별도 ECU 프로세스와 전체
wall-clock 수용은 OPEN이다.
[M12-0 실측·설계](m12-0-orin-nx.md) · [M12-1 배포·재현](m12-1-orin-nx.md) · [M12-1B 최적화 실측](m12-1b-orin-nx.md) · [M12-1C 후보 평가](m12-1c-orin-nx.md) · [M12-2 분산 기능 실측](m12-2-orin-nx.md) · [M12-2B 정산·분산 Runtime](m12-2b-orin-nx.md) · [M12-2B 비동기 CARLA 통합](m12-2b-continuation-orin-nx.md) · [M12-2B 종료 검증](m12-2b-closeout-orin-nx.md) · [M12-2R 분리 ECU와 wall-clock 실측](m12-2r-orin-nx.md) · [프로젝트 상태](../docs/project-status.md) · [M11 기능 기준](../docs/test-plan/m11-functional-protocol.md)

[M12-2R 최종 v3 인수 결과](m12-v3-acceptance.md) · [이전 CARLA 수명주기·지속 운용 기록](m12-lifecycle-endurance.md)

## Host와 Target의 책임

| 경계 | 현재 검증된 경로 | M12 배포 설계 |
| --- | --- | --- |
| 월드·센서·물리 | Host CARLA 0.9.16/UE 4.26에서 월드·센서·NoDrive solver를 소유한다. `m7_1o_run.py`가 서버·전용 실행 경로를 소유하고 `m7_1q_probe.py`가 원본 샘플, 준비·종료, Actual 적용과 영수증을 연결한다. | Host의 단일 Plant Adapter가 물리를 적용하고 센서 송신 및 독립 평가를 Host에 둔다. |
| 차량 SW | `central/`, `zone/`, `vecu/` 및 `interfaces/`가 상태·계획·권한·ECU 기능을 제공한다. `FunctionalRig`가 Host용 release, ECU 결합, 가상 전기 모델 및 NormalStop을 조정한다. | Orin NX에 인지와 Central/Front/Rear·Leaf를 두고 가상 actuator·EV 정산은 Host 단일 native plant로 분리한다. |
| 계획 수용 | Host `planner_fixture`는 원래 scene·pose·가용력과 예정 release를 받아 Classical/Learned 후보와 Supervisor를 호출한다. Controller·배분·보호는 기존 owner에 있다. | 같은 입력의 원래 sequence·capture·expiry를 유지하는 Target 연결을 검증한다. |
| 전송·증거 | `wheel_main.cpp`는 Host subprocess IPC를 처리한다. `planning_trace.hpp`가 계획·선택·Controller 기록을 직렬화하고 독립 감사기가 CAN/P05 lineage, solver와 EV 정산을 검증한다. | 영상·제어/Actual·telemetry를 독립 연결로 운반한다. 1GbE의 첫 후보는 plane별 무손실 압축이며, 측정한 4-timestamp 교환을 바탕으로 clock bridge를 검증한다. |

M12-2의 분산 기능 경로는 원래 INIT와 ZeroOff, 이후 승인 흐름을 사용한다. NX의
vSomeIP 3.7.6·SocketCAN/vCAN은 기존 프로세스 fixture에서 별도 검증했다.
CARLA 폐루프는 기존 로컬 8-role/P05 경로를 사용하며 실제 vSomeIP·SocketCAN
프로세스를 통과하는 종단 간 검증은 OPEN이다. [아키텍처](../docs/architecture/README.md) · [인터페이스](../docs/interfaces/README.md)

## 빌드 선택

| 용도 | 실행 |
| --- | --- |
| Host 개발·회귀 | `cmake --preset host-test`, `cmake --build build/host-test`, `ctest --test-dir build/host-test --output-on-failure`. GoogleTest 1.11.0을 사용한다. |
| Host CARLA와 재생 | `cmake --preset host-sil -DSTRATADRIVE_LEARNED_PLANNER_ORT=ON -DSTRATADRIVE_ORT_ROOT="$STRATADRIVE_ORT_ROOT"` 후 `cmake --build build/host-sil --target m7_wheel_shadow m11_classical_replay m11_learned_infer`를 실행한다. 이 경로는 GoogleTest 없이 빌드한다. ORT를 끄면 Classical과 기존 fixture를 빌드할 수 있다. |
| ARM64 core | `cmake --preset arm64-core` 후 `cmake --build build/arm64-core --target stratadrive_runtime`. GCC cross compiler의 Linux core 라이브러리 빌드다. `STRATADRIVE_TARGET_SYSROOT`로 실제 Target sysroot를 지정할 수 있다. |
| SOME/IP Host 실행 | `-DSTRATADRIVE_SOMEIP_PILOT=ON -Dvsomeip3_DIR=<vSomeIP 3.7.6 config>`. 예로 `someip_front_adapter`를 빌드한다. 현재 파일은 Host 시험 구성을 포함한다. |
| 세부 검증 | `BUILD_TESTING`과 해당 `STRATADRIVE_M7_*_TESTS`, `STRATADRIVE_PERCEPTION_TESTS`, `STRATADRIVE_LONGITUDINAL_EQUIVALENCE` 옵션을 사용한다. DDS/Zenoh 및 PhysX SDK probe는 독립 실험 옵션으로 유지한다. |

ARM64 Host cross build에서 compiler, C++ 표준 라이브러리, pthread와 Linux 사용자 공간
헤더가 필요하다. ORT 활성 시 대상용 ORT **1.23.2** CPU 헤더·라이브러리와 OpenSSL Crypto,
SOME/IP 활성 시 동일 대상의 vSomeIP·Boost 의존성을 준비한다. 현 Host 인지는 Python ORT
1.23.2, NumPy 1.23.5, Pillow 11.3.0 및 CUDA provider로 검증했다. NX의 JetPack 7.2.1/CUDA
13.2에서는 ARM64 CPU ORT 1.23.2와 ARM64 CUDA ORT 1.32.0을 검증했다.
[ARM64·AI 의존성과 검증](m12-1-orin-nx.md#배포-및-설치)

## Reference 자산

[자산 고정 목록](reference-assets.json)에 모델·metadata·calibration·경로·차량 설정의 SHA-256을
기록했다. 각 디렉터리는 옵션 또는 환경 변수로 지정한다.

| 환경 변수 | 하위 파일 및 출처 |
| --- | --- |
| `STRATADRIVE_PERCEPTION_DIR` | `models/dfine-960.onnx`, `models.json`. 기존 Host의 `build/m10-resolution-v2`에 있다. 입력은 2560×1536 BGRA에서 RGB를 분리하고 Pillow bilinear 960×960, float32 NCHW /255와 원본 크기 int64를 전달한다. |
| `STRATADRIVE_PLANNER_DIR` | `native.manifest`, `planner.onnx`. 기존 `/e/StrataDrive-m11-5-following/4204`에 있다. `M11_LEARNED_V3`와 revision 4204가 4202 ONNX 가중치에 4204 감속 디코더를 연결한다. |
| `STRATADRIVE_TRAINING_DIR` | `normalization.json`, `model.json`의 tensor schema 및 4202 export 출처. 기존 `/e/StrataDrive-m11-4/models/formal`에 있다. 여기의 V1 manifest는 4202 재현용이다. |

RGB·Depth는 2560×1536, FOV 90°, 장착 x 1.6m/z 1.7m, pitch −5°, calibration rev 1이다.
10ms 물리에서 10 frame마다 취득하고 기존 4 frame 전달 위상을 사용한다. Localization,
F04 경로·seed, 차량/물리 프로파일과 4204 decoder 설정도 고정 목록에 있다.
[MetricScene 계약](../docs/interfaces/metric-world-model.md) · [Learned tensor 및 디코더](../docs/interfaces/learned-planner.md) · [4204 디코더 구현](../central/planning/learned_planner.cpp)

D-FINE-M 출처와 체크포인트 해시는 기존 registry에 있다. 소스 라이선스는 Apache-2.0이며
checkpoint·데이터 재배포 조건은 원 출처와 함께 검토한다. GRU는 프로젝트의 CARLA 기록에서
학습한 산출물이며 모델 자체의 별도 재배포 라이선스는 확인 대상이다.
[D-FINE 고정 출처](../profiles/perception-model-screen-v2.json) · [라이선스 원문](../third_party/pretrained-screen-v2/dfine/LICENSE) · [GRU 학습 및 모델 봉인](../docs/test-plan/evidence/m11_learned_v1/README.md)

```sh
python3 deploy/check_assets.py \
  --native-infer build/host-sil/tests/integration/carla/m7_1f/m11_learned_infer \
  --perception-python "$STRATADRIVE_PERCEPTION_PYTHON"
```

이 명령은 위 세 환경 변수를 사용한다. `--perception`, `--planner`, `--training`으로
각 경로를 덮어쓸 수 있다. 런타임 옵션을 주면 native 모델 load·tensor·ORT 버전과
Python 패키지 버전·CUDA provider 등록을 추가 확인한다.

## Host 기준 실행과 종료

1. 자산 검증을 통과시키고 Host CARLA 엔진·소스·fixture 경로 및 ORT 활성 native 실행 파일을
   지정한다. 실행 환경은 10ms physics·20Hz 계획·50Hz 제어와 Reference camera 설정을 사용한다.
2. [CARLA 실행 안내](../docs/carla-guide.md)와 [F04 실행·원본](../docs/test-plan/evidence/m11_following_v1/README.md)을
   따라 Host `m7_1o_run.py`를 실행한다. `--metric-camera`의 모델과 manifest는
   `$STRATADRIVE_PERCEPTION_DIR/models/dfine-960.onnx` 및 `$STRATADRIVE_PERCEPTION_DIR/models.json`,
   `--learned-control`은 `$STRATADRIVE_PLANNER_DIR/native.manifest`를 전달한다.
   실행별로 새 runtime/output 경로를 사용한다.
3. runner 결과의 서버/클라이언트 상태와 `trial/result.json`, `trace.jsonl.gz`, 카메라·모델
   hash 및 protection/expiry를 확인한다. 정상 종료는 runner가 자신이 시작한 프로세스 그룹에
   SIGINT를 전달하고 상태를 기록한다. 진단 시 raw를 유지하고 동일 로그를 독립 감사한다.
4. 보드 실측 시 동일 자산의 처리량, 구간별 p50/p95/p99/max, scene-age·deadline 위반,
   CPU/GPU·메모리·온도·클록·전력, P05/Actual·브레이크·정차·복구를 기록한다.
   [측정 범위](../benchmark/README.md)

보드의 현재 15W 전원 모드를 초기 계측 기준으로 사용한다. Target provider·모델 실행,
네트워크 transport 및 서비스 종료는 [M12 단계별 종료 기준](m12-0-orin-nx.md#m12-단계별-구현과-종료-기준)에 따라 검증한다.
