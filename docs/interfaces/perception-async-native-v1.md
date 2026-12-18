# 비동기 카메라 인지와 제어 경계

[4K 입력](../../physical_ai/perception/async_native_v1.py)과 [2K 입력](../../physical_ai/perception/async_native_2k_v1.py)은 [공통 처리 코드](../../physical_ai/perception/native_mailbox.py)에서 대기 프레임 교체, 만료 검사, 완료 기록을 관리한다. 두 경로는 영상 크기와 결과 타입을 각각 검사한다. [교차 입력 시험](../../tests/integration/perception/test_async_native_v1.py)은 다른 해상도에서 생성된 결과를 발행하지 않는지 확인한다.

아래는 [4K 사전 시험 기준](../test-plan/perception-async-native-v1-protocol.md)이다. 영상 인지와 차량 상태 수신·제어를 분리하고 SOME/IP의 Central–Zone–Leaf 명령 경로와 실제 응답 반환 경로를 유지한다.

## 실행과 데이터 소유권

- World/state owner가 실제 snapshot의 frame/source를 관측 clock에 전달한다. 인지 owner는
  world tick을 실행하지 않으며 tick owner가 인지 완료를 기다리는 barrier를 추가하지 않는다.
- SDK callback은3840×2304 BGRA layout·원천 identity를 검사하고 immutable packet을 넘긴다.
  Mutable buffer copy도 mailbox lock 밖에서 수행한다. Callback에서 이미지 검사·변환·추론·
  저장을 하지 않는다. Native live 연결 때 sensor FOV/calibration·취득 주기는 별도로 검증해야 한다.
- `AsyncNativePerception`은 실행 중1개·대기1개·current1개만 소유한다. 대기 packet은 최신으로
  교체하고 overwrite를 기록한다. BGRA→RGB·원본 영상 검사·PIL960 resize·고정 CUDA 모델·
  완성 decoder는 인지 thread에서 실행한다. Backend 초기화는 producer enable 전에 끝낸다.
- Consumer는 `snapshot()`으로 immutable 결과를 조회한다. `drain()`·`close()`·모델 호출을
  제어 job에서 실행하지 않는다. 느린 backend와 독립 실행해도 CPU/GPU·GIL·OS 자원 경쟁이나
  실제 deadline 충족까지 자동으로 보장되지는 않는다.

Source 취득+100ms와 callback entry receipt+100ms를 모두 exclusive로 검사한다. Queuing·
callback copy·색상 변환·전처리·추론이 receipt budget에 포함된다. SDK 전송과 callback 진입 전
copy는 별도다. 반복 조회나 새 envelope는 원래 취득 시각·expiry를 갱신하지 않는다.

두 clock은 직접 차감하지 않는다. Simulation pause 때에도 monotonic wall 만료가 작동한다.
Session 변경·입력 오류·close는 이전 in-flight 결과가 availability를 복원하지 못하게 한다.
Clock regression은 latch한다. Backend가 멈추지 않으면 bounded close는 false를 반환한다.

`NativeResult`는 별도 schema/candidate/모델 SHA와 **3840×2304 native pixel box**다.
기존 S/640 `PerceptionResult`·C++ receiver와 호환되는 것으로 위장하지 않는다.
Unavailable은 빈 검출·clear road·주행 허가가 아니다. 실제 planner 연결 때에는 원래 영상 시각의
metric world model과 fusion이 필요하며,2D box를 직접 차량 command로 변환하지 않는다.
여러 입력을 합칠 때 가장 오래된 dependency를 보존하며 기존 wheel/command 기한을 늘리지 않는다.

## 현재 검증 범위

아래 수치는 V1 및 초기4K 후속의 당시 실행 결과다. 최신2K/4K·준비·실제 비동기 월드 비교는
[현재 상태](../project-status.md#최신-m10-판단)를 따른다. opt-in2K 타입과 입력 버퍼 계약은
[인지 공통 계약](perception.md)에 정의한다. 원래4K V1의 schema/box 범위를2K로 해석하지 않는다.

[실행 기록](../test-plan/evidence/m10_async_native_v1/README.md)은 이미 소비한 개발3장 BGRA를
재생한 component 시험이다. State producer100Hz·observational control consumer50Hz·
camera offer20Hz와 CUDA owner를 독립 thread로 실행했다. 이 consumer는 실제 차량 제어기가 아니다.
실제 CARLA renderer·SDK ingress·Zone/Leaf·차량 운동/보호를 연결한 시험도 아니다.

정상6초에서 state600/control300/camera120개 job을 관측했다. 인지43개 완료는 모두100ms
기한을 초과해 **publication0**이었다. Callback→backend return P95는202.68ms이고,
모델 추론 자체 P95는20.23ms다. 비동기 분리는 동작하지만 현재4K CPU 변환·전처리 비용으로
유효한 인지를 공급하지 못했다. 이 결과를50/100Hz 실제 제어 또는 live 인지20Hz 수용으로 올리지 않는다.

후속 [전처리·live 기록](../test-plan/evidence/m10_native_preprocess_v1/README.md)은 같은 입력84장
동등성과 재생46회 발행/21개 frame 소비를 확인했다. 실제 CARLA SDK·센서 설정을 연결했으나
공유 GPU에서는37개 모두 late로 fresh-output gate가 실패했다. 따라서 실제 부하에서100ms 내
인지 공급 확보와 기존 제어 경로의 수신/적용 시각·원천 age·보호 검증이 남아 있다.
CARLA의 고정 step/단일 tick owner와 노드의 비동기 실행은 함께 사용할 수 있다.
Thor/Orin 각각의 전체 stack 배포·보드 최적화는 이후 단계다.


[Native CPU 후속](../test-plan/evidence/m10_native_kernel_v1/README.md)은 원래 입력 tensor를
유지하며4K BGRA에서 직접 RGB960을 계산한다. `TracedNativePerception`은 V1 admission을
유지하면서 실제 완료 판정의 두 clock과 source-only/receipt-only/both 원인을 bounded 기록한다.
Trace 조회/복사는 진단·lifecycle에만 사용하고 callback/consumer에서는 호출하지 않는다.
실제 카메라36장 중27개 fresh 소비를 확인했지만 초기4회 late와 약13Hz camera 한계는 남아 있다.
Native kernel instance의 scratch/output은 하나의 인지 owner가 소유하며 동시 호출하지 않는다.
보드별 새 빌드·입력 동등성, startup 준비/반복 live·기존 보호/Actual 경로는 추가 검증한다.
