# 문서 안내

[프로젝트 소개와 첫 실행](../README.md) · [CARLA 주행 화면](media/carla/README.md) · [현재 검증 결과](project-status.md) · [다음 단계](roadmap.md)

[최소 체크아웃](development-guide.md#host-시험용-최소-체크아웃)에서는 CARLA와 Jetson 없이 전원 예제와 Host 시험을 실행할 수 있다. 주행 결과를 먼저 확인하려면 [추종 중 감속과 정차](media/carla/README.md#20kmh-분산-실시간-주행)에서 카메라 두 장과 같은 회차의 속도·간격 그래프를 비교한다.

## 목적별 시작점

| 하고 싶은 일 | 먼저 읽을 문서 | 이어서 볼 자료 |
| --- | --- | --- |
| 제어 명령이 차량까지 전달되는 과정 이해하기 | [시스템 구성도](architecture/README.md#orin-nx와-host의-분산-실행) | [코드와 예제](learning/README.md) · [위치 추정과 주행 계획](architecture/m11-planning.md) |
| CARLA에서 주행을 보고 녹화하기 | [CARLA 준비와 실행](carla-guide.md) | [정상 정차 영상 만들기](carla-guide.md#주행-영상-보기) |
| 영상 인지 모델 실행하기 | [RGB 추론과 평가](perception-guide.md) | [모델 선정과 비교](perception-model-selection.md) · [검증 절차](test-plan/perception-protocol.md) |
| Jetson Orin NX에서 분산 실행하기 | [빌드와 배포](../deploy/README.md) | [속도별 시험](../deploy/m14-results.md) · [저속 장시간 주행](../deploy/m14-learned-refresh.md#실측-수신-시각과-5분-제어) |
| 하위 ECU가 제동력을 만드는 과정 읽기 | [Zone과 ECU의 역할](architecture/README.md#하위-ecu의-역할) | [배분기](../central/control_allocation/control_allocation.cpp) · [CAN 신호](interfaces/can.md) |
| 결과와 한계 확인하기 | [프로젝트 상태](project-status.md) | [시험별 검증 근거](test-plan/README.md) · [실행 원본 복원](test-plan/artifact-storage.md) |

## 저장소에서 코드 찾기

| 관심 영역 | 실행 코드 | 입력과 검증 |
| --- | --- | --- |
| 영상에서 주행 계획까지 | [영상 인지](../physical_ai/perception/) · [주변 환경](../central/world_model/) · [계획](../central/planning/) | [프로필](../profiles/README.md) · [인지 시험](../tests/integration/perception/) |
| 차량 제어와 통신 | [중앙 제어기](../central/) · [Zone](../zone/) · [가상 ECU](../vecu/) | [인터페이스](../interfaces/) · [단위 시험](../tests/unit/) |
| 물리와 분산 실행 | [시뮬레이션](../simulation/) · [배포와 실측](../deploy/README.md) | [CARLA 시나리오](../tests/integration/carla/scenarios/) · [영상 도구](../tools/carla/) |

## 설계와 검증 기준

| 분야 | 문서 |
| --- | --- |
| 요구사항과 안전 | [시스템](requirements/system-requirements.md) · [시간](requirements/timing-requirements.md) · [안전](requirements/safety-requirements.md) · [HARA 초안](safety/concept-study.md) |
| 통신과 물리 | [인터페이스 목록](interfaces/README.md) · [CAN](interfaces/can.md) · [CARLA 물리 연동](interfaces/carla-plant-adapter.md) |
| 인지와 계획 | [영상 입력](interfaces/perception.md) · [비동기 실행](interfaces/perception-async-native-v1.md) · [위치 추정](interfaces/localization.md) · [주변 환경 모델](interfaces/metric-world-model.md) · [Learned Planner](interfaces/learned-planner.md) |
| 진단과 보존 | [고장과 DTC](interfaces/diagnostics.md) · [세션 기록 이관](interfaces/epoch-retention.md) · [검증 절차](test-plan/diagnostics-protocol.md) |
| 시험 설계 | [검증 전략](test-plan/verification-strategy.md) · [시나리오](test-plan/scenario-baseline.md) · [요구사항 추적](test-plan/requirements-traceability.md) |

## 문서 관리

[개발 정책](development-guide.md)에 따라 현재 판정은 `project-status.md`, 예정 작업은 `roadmap.md`, 측정값과 재현 절차는 해당 시험 보고서에서 관리한다. 프로젝트 README에는 소개와 실행 방법을 남긴다.

[보관 문서](archive/README.md)에서 설계 결정과 이전 단계의 검토를 찾을 수 있다. 과거 기록의 판정과 다음 작업은 당시 실행 조건에만 해당한다. [문서 이름 규칙](development-guide.md#문서-이름-규칙)
