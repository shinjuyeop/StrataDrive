# Pre-M12 정리 및 검증

기능 기준은 `962d2c3e9e6f2fd6513ff614d021fdc52ff8221d`이다. M11의 Simulation-time
Functional Integration 판정을 유지한다. Orin NX의 실행과 실시간 수용은 M12에서 진행한다.
[프로젝트 상태](../project-status.md) · [M11 기능 시험 기준](m11-functional-protocol.md)

## 저장소와 실행 책임

| 경로 | 정리 결과 |
| --- | --- |
| `central/`, `zone/`, `vecu/`, `interfaces/`, `simulation/` | EKF, MetricScene, Classical/Learned, Safety Supervisor, Controller·ECU와 전기/액추에이터 모델을 기존 소유 경계에 유지했다. Linux C++ 라이브러리를 `stratadrive_runtime` 빌드 대상으로 묶었다. |
| `tests/integration/carla/` | `m7_1f/planner_fixture`에 Host 계획 release·admission·감사 기록을 모았다. `FunctionalRig`가 예정 release, 가용력·제어와 Central–Zone–Leaf 결합을 조정한다. `m7_1g/wheel_main.cpp`는 native IPC 및 입력 수용을 유지하고, 계획/선택 기록 직렬화는 `planning_trace.hpp`가 담당한다. |
| `tests/`, `tools/` | `m7_1o_run.py`가 CARLA 서버·고정 probe snapshot을 소유한다. `m7_1q_probe.py`가 센서·fault·실제 물리 연결을 유지하며 native argv 구성은 별도 함수로 검증 가능하게 했다. 독립 replay·Actual·solver 감사기는 기존 경로에 있다. |
| `physical_ai/`, `models/`, `profiles/`, `third_party/` | 현재 추론·학습·정규화와 독립 MIL, 고정 시험 입력 및 모델 선정/재현 출처를 유지했다. |
| `deploy/`, `benchmark/` | Host/Target 책임과 실행·종료, 자산 검증과 보드 계측 기준을 추가했다. [실행 안내](../../deploy/README.md) · [계측 기준](../../benchmark/README.md) |
| `docs/` | 루트 README는 목적·시스템·실행·정량 근거 중심으로 줄였다. 아키텍처에서 D-FINE-M960과 최종 GRU 조합을 과거 YOLOX 기록과 구분했다. 상태 문서는 현재 판정을 유지하고 M10 wall-clock 경과는 archive로 옮겼다. 로드맵은 M12와 후속 선택에 집중한다. [문서 목록](../README.md) · [M10 실측 이력](../archive/m10-wall-clock-history.md) · [로드맵](../roadmap.md) |

삭제한 파일은 빈 `.gitkeep` 28개다. 그중 21개는 다른 추적 파일이 없던 예약 디렉터리였다.
디렉터리로만 남았던 `central/control/` 참조는 실제 `central/lateral/`과
`central/longitudinal/`로 갱신했다. `.gitignore`는 사용처가 없던 `models/.gitkeep` 예외를
정리하고 생성되는 Ruff cache를 제외했다. LFS와 원본 CRLF/공백 보존에 사용하는
`.gitattributes` 규칙은 그대로 적용했다.

CARLA runner, 설정/profile, M4–M11 replay 도구와 third-party 211개 파일을 CMake·시험
runner·문서·고정 snapshot의 사용처를 기준으로 검토했다. YOLOX·RT-DETR·NanoDet 등의
선정 기록과 소스 고정본, Pillow 수치 동등성 자료, Trampoline 고정 의존성은 과거 비교와
재현에 필요하다. 새 필수 라이브러리를 추가하지 않았다. 기존 ADR과 요구사항 추적성 문서,
시험 증거·해시 및 사용자 작업 파일 두 개를 보존했다.
[설계 결정](../archive/design-decisions.md) · [요구사항 추적성](requirements-traceability.md)

## 자산과 보관

최종 실행 자산은 **4202 ONNX 가중치 + 4204 감속 디코더**다. 4204 V3 manifest, D-FINE-M960,
전처리 metadata, 학습 normalization 및 입력 schema, 카메라·차량·경로 profile을 SHA-256으로
고정했다. 기존 로컬 모델을 읽어 native ORT 1.23.2 모델 load·입출력 계약과 Python 패키지
버전·CUDA provider 등록을 검사했다. 4202 실행 manifest 대입, 자산 누락, 변경된 ONNX 및
CUDA provider가 없는 환경은 preflight에서 거부했다.
[잠금 목록](../../deploy/reference-assets.json) · [자산 검사 명령](../../deploy/README.md#reference-자산)

| 범위 | 기준 및 정리 결과 |
| --- | --- |
| 전체 추적 checkout | 21,386개·7.46951GB → 21,368개·약 7.46953GB. LFS pointer는 pointer 크기로 합산한다. |
| `docs/test-plan/evidence/` checkout | 19,386개, Git blob 크기 합 7,441,733,000B. 일반 Git 파일 19,351개와 LFS pointer 35개의 기존 경로와 내용을 유지했다. |
| LFS 논리 payload | 35개, 3,481,235,236B를 유지했다. checkout의 pointer 바이트와 구분한다. |
| 로컬 Git pack | 기준 6.81GiB. 기존 pack을 유지했다. GitHub 계정 사용량은 측정하지 않았다. |

M7 split raw trace, M9 검증 묶음, M10 실행별 manifest 사본 및 LFS trace를 크기와 Git
object ID로 조사했다. 1MiB를 넘는 중복 blob은 7종이다. 여러 경로의 같은 blob은 Git 객체 저장에서 공유된다.
기존 경로는 당시 해시 목록과 복원 명령에서 사용하며, 외부 사본의 독립 복원까지 입증되지
않은 원본은 추적을 유지했다. 기존 evidence 트리와 LFS pointer는 기준과 같은 object ID다.
[보관·복원 기준](artifact-storage.md)

## 동작 보존

| 검사 | 결과 |
| --- | --- |
| Host Release baseline과 정리 후 전체 CTest | 각각 1,725/1,726. 1,726개 판정이 동일했고 기존 `M4AsyncRuntime.TransportTraceCorrelatesOriginalAuthorityWithoutChangingPhysicalResponse`만 실패했다. |
| ORT·SIL·SOME/IP | GoogleTest discovery를 비활성화한 Host에서 ORT 활성 standalone runner·Classical replay·Learned infer를 빌드했다. ORT 활성 C++ 기능 시험 43/43, wheel 시험 48/48, Python Learned dataset 시험 4/4. Host vSomeIP 3.7.6 Front adapter 빌드도 성공했다. |
| ARM64 core Release | GNU 11.4 교차 빌드 성공, planning object ELF aarch64 확인. GCC가 경고한 배터리 센서의 `optional` 초기화를 동일 유효 판정과 전달값의 두 경로로 명시했다. |
| M11-4 출력 동등성 | 봉인된 독립 표본 2,851개. PyTorch ↔ Python/native ORT 최대 절대오차 `9.537e-7`, Python ↔ native ORT 출력은 동일했다. |
| 4204 F04 기록 재생 | Seed 11·29 각각 416회 release 일치, warmup 11회 뒤 채택 405회. 양쪽 seed 모두 raw·adjusted·following 최대 절대 차이 0이었다. 계획·제어 계보 오류 0, 실제 Learned 사용 1,007/1,012회(99.51%)를 재현했다. |
| 변경 후 CARLA F04 smoke, seed 29 | 2,300 physics step·카메라 230쌍, 추종 속도 차 MAE 0.141m/s, 최소 간격 3.525m·p95 4.439m, 정상 정지·보호 전환 0건, Learned 1,007/1,012회(99.51%), 계획·제어 계보 오류 0. 독립 Actual·solver/EV 정산 감사 2,300/2,300 통과. |
| 문서 링크·추적성 | 변경 문서와 유입 링크, 추적성 및 ADR의 로컬 경로·anchor 696개를 검사했다. ADR 129개와 요구사항 추적성 원문을 유지했다. |
| Host runner 경계 | baseline과 native argv 144조합 및 동결 source 12개 순서가 일치했다. |

기준 F04 원본은 `/e/StrataDrive-m11-5-following/f04-{11,29}-4204/trial`,
새 폐루프·독립 감사는 `/e/StrataDrive-pre-m12/f04-29-final/`, 기존 원본 재생은
`/e/StrataDrive-pre-m12/replay/`에 있다. 빌드와 CTest 로그는
Host `build/pre-m12/`에 있다. [봉인된 F04 근거와 대표 그림](evidence/m11_following_v1/README.md)

## M12 첫 작업

Orin NX에서 사용할 JetPack/L4T·libstdc++·CUDA/cuDNN·ORT 조합과 Target 프로세스 및 서비스
lifecycle을 고정한다. Host CARLA와 Target 간 typed scene/pose/명령/Actual의 직렬화, 운반,
원래 source/expiry 및 clock domain 유지·재가입 보호를 검증한다. ARM64 core 교차 빌드는
보드용 sysroot와 GPU provider를 사용하지 않았다. 동일 2K·10Hz Reference의 wall-clock 측정과
정상 정차·인계·HV-off·Complete를 보드에서 검증하고 Thor 비교는 가용 이후 진행한다.
[M12 실행 경계](../../deploy/README.md#host와-target의-책임)
