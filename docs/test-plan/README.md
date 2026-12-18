# 검증 안내

현재 검증 범위와 미해결 항목은 [프로젝트 상태](../project-status.md)에서 관리한다.
[검증 전략](verification-strategy.md)과 [시나리오](scenario-baseline.md)에서 시험 방법과 고정 입력을 확인한다.
[요구사항 추적표](requirements-traceability.md)와 [구성요소 추적표](component-traceability.csv)는 요구사항을 코드와 시험 결과에 연결한다.

## 현재 작업의 검증 근거

| 분야 | 시험과 원본 |
| --- | --- |
| M14 분산 실시간 | [20km/h 제어·입력 상실](../../deploy/m14-1-wall20.md) · [정지 차량](../../deploy/m14-1-wall-obstacle.md) · [횡단 보행자](../../deploy/m14-1-wall-crossing.md) · [실시간 추종과 감시](../../deploy/m14-1-wall-control.md) · [차간 거리와 화면](../media/carla/README.md#20kmh-분산-실시간-주행) · [40km/h 미통과 원인](../../deploy/m14-2-horizon.md) |
| M14 속도 확대 | [40km/h 직선](../../deploy/m14-2-straight40.md) · [급감속과 곡선](../../deploy/m14-2-interactions.md) · [60km/h 직선](../../deploy/m14-3-straight60.md) |
| M14 속도별 검증 | [운행 조건과 검증 계획](m14-speed-protocol.md) · [노선과 거리 계산](../../deploy/m14-0-route-study.md) · [20km/h 직선 주행](../../deploy/m14-1-straight20.md) · [정지 차량](../../deploy/m14-1-stopped-car.md) · [횡단 보행자](../../deploy/m14-1-crossing.md) · [정속 선행차](../../deploy/m14-1-follow.md) |
| M13 실시간 제어 | [5분과 15분 비교](../../deploy/m14-learned-refresh.md#실측-수신-시각과-5분-제어) · [초기 장시간 시험](../../deploy/m13-24-active-endurance.md) · [수치와 해시](../../deploy/m13-24-active-endurance.json) · [주제별 실측 보고서](../../deploy/README.md#m13-실측-보고서) |
| M13 시뮬레이션 시간 | [분산 기능 시험](../../deploy/m13-functional-sil.md) · [4302의 장애물·추종 결과](../../deploy/m13-22-pose-delivery.md#m13-누적-확인-범위) |
| M12 분산 실행 | [Orin NX 배포와 실측](../../deploy/README.md#m12-배포와-실측) · [시간 요구와 저속 실행 판정](../../deploy/m12-runtime-qualification.md) |
| M11 기능 설계·검증 | [단계별 종료 기준과 필수 시나리오](m11-functional-protocol.md) · [M11-1 GNSS/IMU·EKF 검증](evidence/m11_localization_v1/README.md) · [M11-2 RGB/Depth metric 검증](evidence/m11_metric_world_v1/README.md) |
| M10 반복 시험의 sudo 인증 | [최초 한 번 설치·전용 명령·제거](m10-host-lease-automation.md) |
| M10 물리·영상 동시 실행과 Host 부하 | [30초2회 통과·5분 GC 뒤 만료](evidence/m10_gc_recovery_v3/README.md) · [owner4/image2 비교 후보](evidence/m10_gc_owner4_v1/README.md) · [사전 프로토콜](perception-gc-owner4-v1-protocol.md) · [이전 시험 목록](../archive/implementation-history.md#m10-host-실행-이력) |
| 인지 후보·독립 품질 | [모델 선정](../perception-model-selection.md) · [V9 평가](evidence/m10_quality_v9/README.md) · [해상도 후보](evidence/m10_resolution_v2/README.md) |
| 2K/4K 실제 수신·지연 | [동일 조건 비교](evidence/m10_source_compare_v2/README.md) · [제한된2K 지연 개선·미채택 조건](evidence/m10_latency_2k_v1/README.md) |
| 비동기 상태·인지·조회 | [실제 월드](evidence/m10_world_async_v1/README.md) · [준비·반복 관측](evidence/m10_native_startup_v1/README.md) |

## 대표 실행 결과

아래는 버전별 실행을 찾는 목록이다. 당시의 PASS/FAIL을 유지하며 최신 수용 판정은 상태 문서를 따른다.

| 수용 범위 | 원본·재현·제한 |
| --- | --- |
| M10 Host 영상 인지 | [실제 YOLOX·CARLA60pair·tracking·부하·고장·정확도 제한](evidence/m10_perception/README.md) |
| M10 준비·live ingress | [공유 GPU·실제 카메라·고장4조건·RGB 설정](evidence/m10_live_perception/README.md) |
| M10 native4K 비동기 component | [독립 state/관측 consumer·CUDA 재생·고장·100ms 초과·원래 fixture 실패](evidence/m10_async_native_v1/README.md) |
| M10 정확도 확장·후보 비교 | [개발/보류 각81배치·고정 gate·후보 미채택·정답 한계](evidence/m10_quality/README.md) |
| M10 Rider v2 사전 고정 평가 | [새162배치·실제 pose·조건별 coverage·확대 후보 비교](evidence/m10_quality_v2/README.md) |
| M10 자산·가시성 준비와 모델 비교 | [V3 별도 준비셋·S/M·새 개발/보류 평가](evidence/m10_quality_v3/README.md) |
| M10 실제 site 도로 맞춤 준비 | [V4 경로 전체 검사·198장 준비·미래 평가 계획 봉인](evidence/m10_road_preparation_v4/README.md) |
| M10 V7 고정 L6·새215/127번 | [새 준비198장·개발/보류162개·strict gate·시작 실패/복구·감사](evidence/m10_quality_v7/README.md) |
| M10 첫 전용 자료 L6 학습 | [24epoch·개발 checkpoint 선택·ONNX/수치·원본 재감사](evidence/m10_training_v1/README.md) |
| M10 전용 개발·학습 데이터 | [Train813/validation267·다양한 시야/기상·작은 양성·실패/재감사](evidence/m10_domain_data_v1/README.md) |
| M10 고정 L 모델·확대 시야 판단 | [V6 준비198장·새162개·사전 지명·원본 재현](evidence/m10_quality_v6/README.md) |
| M10 다중 시야 후보·새 평가 | [V5 준비198장·새162개·개발 PASS·보류 FAIL·재감사](evidence/m10_quality_v5/README.md) |
| M10 도로 맞춤 정확도 평가 | [V4 새81+81개·기존1387개 제외·고정 후보 비교](evidence/m10_quality_v4/README.md) |
| 감독 복구·Epoch 송수신 | [정상 정지·명시적 clear·SOME/IP rollover 재시작](evidence/supervised-recovery-delivery/README.md) |
| 고정 송신원 Epoch 병합 | [이전 tail 지연·세션 장벽·SOME/IP 강제 종료 후 병합](evidence/epoch-merge/README.md) |
| Native 속도 감독 운영 연결 | [BMS 가용력·보호·DTC와 실제 CARLA 두 실행](evidence/runtime-speed-connection/README.md) |
| 선택형 기록 이관·가용력 목표·M10 Host 착수 | [상태 보존·기존 제어 연결·제약](evidence/remaining-improvements/README.md) |
| 이전 milestone 소프트웨어 후속 | [제동 피드백·저장 실패/중단 경계](evidence/milestone-followup/README.md) |
| M9 이후 문서·진단 코드 정리 | [공통 발행기·decoder 동등성·회귀](evidence/post-m9-refactor/README.md) |
| M9 유한 Host·simulation10ms 마감 | [SDK 부하7/7·서비스18/18·CARLA4/4](evidence/m9_followup/README.md) |
| M9 Clock/Power 복구·비활성 기록 보존 | [차량 조합·archive/restore·선행 부하 실패](evidence/m9_remaining/README.md) |
| M8 제어기·고정 fixture 기능 SIL | [종료 검토](../archive/milestone-reviews.md#m8) · [마감 무결성](evidence/m8_closeout/README.md) |
| M7 simulation-time 기능 | [연속 주행·영상·보호·고장7조건](evidence/m7_carla_integrated/simulation-time/README.md) |
| M7 제한 wall 실행 | [비영상 wall5-hv50-v1](evidence/m7_carla_wall_guard/carla-runtime/hv-budget-v1/README.md) |
| M6 Host SIL/Python MIL | [SimpleVehicle](evidence/m6_simple_vehicle/README.md) · [최종 물리 응답](evidence/m6_physical_response/README.md) |
| M5 3-process SOME/IP·8-role | [Rear adapter](evidence/m5_someip_rear_adapter/README.md) |

## 진단 분야별 근거

M9는 [Fault event/DTC 계약](../interfaces/diagnostics.md)과
[component·통합 프로토콜](diagnostics-protocol.md)을 기준으로 검증했다.
정상 성공과 고장에 대한 예상 거절, 기능과 wall 성능, sanitizer 검사는 구분한다.

| 경계 | 근거·고정 조건 |
| --- | --- |
| 집계·기록·clear·재고장 | [component](evidence/m9_diagnostics_component/README.md) · [Speed 복구/clear](evidence/m9_speed_recovery/README.md) |
| 소유자별 실제 검출·보호·차량 응답 | [Owner](evidence/m9_owner_sources/README.md) · [Gateway/BMS/Power](evidence/m9_native_causes/README.md) · [센서 matrix](evidence/m9_sensor_matrix/README.md) |
| 기동·Clock·Power lifecycle | [Startup](evidence/m9_startup_sources/README.md) · [Clock](clock-recovery-protocol.md) · [Power](power-lifecycle-vehicle-protocol.md) |
| 전달·재기동·연속성 | [native 배선](evidence/m9_native_routing/README.md) · [발행자 adoption](evidence/m9_producer_adoption/README.md) · [Central 재기동](evidence/m9_central_restart/README.md) |
| 인가·심사·명시적 해제 | [로컬 서비스](evidence/m9_continuity_service/README.md) · [서비스/sanitizer 분리](service-validation-protocol.md) |
| CARLA 실제 fault chain | [입력·ACK/link·제동 timeout](evidence/m9_completion/README.md) · [silent loss·10ms 수용 계약](carla-sampled-actual-protocol.md) |
| SDK 부하와 실제 응답 | [FIFO1 배치](sdk-fifo-protocol.md) · [유한 soak](service-soak-protocol.md) · [응답 감사](service-response-protocol.md) |
| 저장 실패·유한 보존 | [Proposal 이전 incident](evidence/m9_bootstrap/README.md) · [archive/restore](diagnostic-retention-protocol.md) |

세부 개발 순서·실패·미채택 후보와 전체 과거 실행 목록은
[구현·검증 이력](../archive/implementation-history.md#과거-실행-근거-찾기)에 모았다.
이전 분모와 최신 수용 결과를 합쳐 전체 PASS로 표시하지 않는다.

## Evidence 보관 규칙

`evidence/`는 실행별 원본이다. 디렉터리 이름·timestamp·source snapshot·hash를 바꾸거나
실패를 최신 통과로 덮어쓰지 않는다. README는 당시 판정과 재현 방법이며, raw CSV/log·센서·
JSON·journal은 실행 증거다. 대형 카메라·실험·반복 실행 묶음은 Git 추적을 해제하고 로컬 원본을
보존한다. [산출물 보관·복원 안내](artifact-storage.md)와 [제외 목록](artifact-inventory.csv)을 따른다.
과거 README의 LFS 다운로드 안내와 원본 검증 명령은 해당 원본을 별도로 확보한 뒤 적용한다.
`SHA256SUMS`와 기존 manifest/hash는 당시 원본의 식별자로 유지하며, 전체 원본을 복원한 경우에만
전체 무결성·raw replay를 검사한다. Git에 남은 요약·로그만으로 전체 재현 통과를 주장하지 않는다.

M7-1a–1s 등 고정 식별자는 당시 개별 시험에 유지한다. 현존 runner가 읽는 protocol 경로도
그대로 둔다. 현재 CARLA 재실행은 [실행 안내](../carla-guide.md), 문서·코드 변경 원칙은
[개발 정책](../development-guide.md)을 따른다.

[4K 전처리 동등성·live 비동기 후속](evidence/m10_native_preprocess_v1/README.md): 개발84장 입력 동등성, 재생4조건, 실제4K 카메라60개와 모든37개 late 실패, 원본·source 재감사 및5689개 미래 제외.

[Native CPU4K·실제 fresh-output](evidence/m10_native_kernel_v1/README.md): 개발84장/실제72장 exact 입력,4개 replay/2개 실제 조건,27개 fresh·초기4개 late·clock별 원인,source533개와5761개 제외 union.
