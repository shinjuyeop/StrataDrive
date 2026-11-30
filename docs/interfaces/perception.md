# Host 영상 인지 계약

`m10-perception-host-v1`은 M10의 첫 **2D RGB 객체 검출·tracking Host 프로파일**이다.
학습된 주행 판단은 M11이다. 거리·속도·충돌 위험·주행 가능 영역을 2D box로 추측하지 않는다.
전체 ODD 인지 성능, 실시간/Jetson 수용과 차량 제어 연결은 이 프로파일의 완료 조건이 아니다.

## 모델과 입력

[고정 프로파일](../../profiles/perception-host-v1.json)은 OpenCV Zoo의 YOLOX-S COCO 사전학습
ONNX FP32를 commit·SHA256·크기와 함께 지정한다. 가중치는 명시적인 fetch 명령으로만 받으며
추론 생성자에서 다운로드하지 않는다. Apache-2.0 license와 출처를 함께 보존한다.
CPUExecutionProvider·4개 intra-op/1개 inter-op thread를 명시한다. GPU로 실행했다고 표시하지 않는다.

선택형 `--execution cuda`는 [별도 Host 실행 descriptor](../../profiles/perception-cuda-host-v1.json)를
검사한다. ORT1.23.2·CUDA device0·FP32/TF32 off·HEURISTIC convolution·2GiB allocator limit와
CPU node fallback 금지를 고정한다. Semantic/model/threshold 계약은 동일하다. Provider option
readback과 같은 RGB의 CPU/CUDA raw tensor·box 동등성을 확인한다. 첫 cold 추론도 분모에 남는다.
등록 provider 목록에 CPU가 보여도 graph의 CPU 배정은 명시적 금지 설정으로 거절한다.
GPU 사용 불가/설정 불일치는 초기화 실패이며 몰래 CPU로 재실행하지 않는다.
[ORT CUDA 설정](https://onnxruntime.ai/docs/execution-providers/CUDA-ExecutionProvider.html)을 따른다.

Camera는 640×384 RGB8·20Hz·수평 FOV90° pinhole이다. Calibration revision과 실제 pose는
별도 식별하며 frame metadata는 epoch, clock instance, camera, frame, 취득 ns를 가진다.
CARLA BGRA→RGB 변환은 sensor adapter에서 한 번 수행한다. 입력은 RGB immutable bytes다.
GT instance/semantic/depth·actor 정답은 추론 입력 type에 없다.

명백한 영상 정보 상실은 추론 전에 unavailable로 처리한다. RGB→8bit luma 표준편차<2,
luma≤5 비율>98%, luma≥250 비율>98% 중 하나면 flat/blackout/whiteout이다. 이는 초기 Host
입력 건전성 fixture이며 렌즈 일부 가림·흐림·미검출·전체 ODD를 검출한다는 보장이 아니다.
균일한 영상에서 검출0개를 정상 빈 도로로 해석하지 않기 위한 별도 검사다.

전처리는 원본 RGB 순서·좌상단 배치·114 padding·bilinear resize, `[1,3,640,640]` float32
0..255다. Mean/std나 /255는 적용하지 않는다. 출력 `[1,8400,85]`를 stride8/16/32 grid로
복원하고 objectness×class confidence≥0.35, class별 IoU>0.5 NMS를 적용한다.
COCO class0/1/2/3/5/7(person/bicycle/car/motorcycle/bus/truck)만 내보낸다.
Score 내림차순·동점 anchor 순서이며 NMS 전1000개, 후100개 초과는 **unavailable**이다.
잘라낸 목록을 완전한 정상 결과로 내보내지 않는다. Image 밖/padding box는 원본 경계로 clip하고
면적0을 제외한다. NaN/Inf·잘못된 shape/score·decode overflow는 전체 결과를 무효로 한다.

## 출력·신선도·세션

고정 native4K/모델960 후보에는 [별도 비동기 경계](perception-async-native-v1.md)를 추가했다.
해당 결과는 아래의 기존 S/640 schema와 구분하며 runtime을 자동 교체하지 않는다.

출력은 half-open `[x1,y1,x2,y2)` **원본 image pixel** box·class·confidence다.
정상 결과의 빈 목록은 `valid=true`다. 검출 실패/timeout과 구분하며 빈 목록도 도로가 안전하다는
증거가 아니다. Model hash·profile revision·calibration·camera·epoch·clock·frame·취득 ns를 보존한다.

Expiry는 **취득+100ms, exclusive**다. Completion/publish/consumer 시각은 별도이며 취득을
갱신하지 않는다. 이 수치는 영상 경계 전용으로 기존 wheel/command30ms 계약을 늘리지 않는다.
Host processing budget도100ms이며 monotonic wall의 submit→완료에 적용한다. Simulation ns와
wall ns를 차감하지 않는다. Offline replay의 source clock과 wall 처리 지연은 별도로 보고한다.
20Hz 입력에서 처리량 부족/overload를 숨기지 않으며 100ms budget은50ms throughput 보장이 아니다.

Worker는 single inference owner·대기1개 latest-frame queue다. 새 frame이 대기를 대체하면 drop을
기록한다. 실행 중 추론을 강제 중단하거나 늦은 출력을 정상 완료로 바꾸지 않는다. Completion 때
generation·현재 source age·wall budget을 재검사한다. Session 전환 중 과거 완료는 폐기한다.
정지 시 join timeout이면 worker가 멈췄다고 보고하지 않는다. Inference exception은 unavailable이다.

### 명시적 준비와 실제 카메라 수신

선택형 [startup descriptor](../../profiles/perception-startup-host-v1.json)는 기존 모델·threshold를
유지하고 `require_preparation=True` worker에 별도의 준비 단계를 추가한다. `prepare()`는 동일한
추론 owner에서 고정 synthetic RGB gradient를 정확히3회 실행한다. 첫 cold call도 모두 기록한다.
전체 준비10s exclusive, 뒤2회 각각100ms exclusive를 만족해야 `READY`다. Model 생성 비용은
별도로 측정하며 이10s에는 포함되지 않는다. `NOT_REQUESTED/PREPARING/FAILED/CANCELLED`에서는
INIT·센서 제출을 열지 않는다. 준비 성공 후에도 명시적 INIT가 필요하며 probe는 센서/track/C++
출력으로 발행하지 않는다. 준비 실패·clock 역행·timeout은 같은 worker에서 재시도하지 않는다.
Timeout 뒤 돌아온 backend가 READY를 복원하지 못하며, thread 정지는 실제 join 성공으로만 판정한다.
READY는 모델 실행 준비 상태다. 현재 영상의 가용성·정확도·운행 허가를 의미하지 않는다.

기존 기본 경로와 offline CLI는 준비를 생략하고 첫 cold sensor call을 원래 분모에 포함한다.
선택형 준비 경로는 startup3회와 센서 처리 분모·시간을 **둘 다** 보고한다. 이전 v1 측정의 cold
call을 삭제하거나 성공으로 바꾸지 않는다.

`BgraCameraIngress`는640×384 BGRA callback을 immutable copy로 보관하는 latest1 slot이다.
추론·disk IO를 callback에서 실행하지 않는다. Tick owner는 실제 snapshot의 frame/source를
최대128개 기억하며, 일치하는 callback만 RGB로 변환해 worker의 별도 latest1 queue에 넘긴다.
아직 tick이 완료되지 않은 callback은 기다리고, 관측되지 않은 오래된 frame·timestamp 불일치·
layout/단조성 오류는 무효화한다. SDK floating timestamp 반올림 비교 허용오차는1µs이며 원천
timestamp를 snapshot 값으로 교체하지 않는다. 관측 clock의 연속 tick10ms 오류는 latch한다.

이 경로의 wall budget은 adapter `offer` 수신 시각부터 완료까지100ms다. Queue·RGB 변환 시간을
포함하며 pump 시각으로 갱신하지 않는다. Snapshot도 같은 receipt+100ms에 만료되므로 source
simulation clock이 멈춘 경우에도 이전 결과를 무기한 유지하지 않는다. Receipt가 없는 기존
`submit` 호출은 submit 시각을 사용한다. 원래 source+100ms 검사도 함께 유지한다.
Camera 오류·닫힘은 pending/current와 실행 중 generation을 무효화한다.

실제 CARLA fixture는 기존 설치의 `StrataM7SensorFrame5`·`StrataM7NativeProbe` 두 flag와
camera `role_name=m7_frame5`를 함께 적용해 **원래 frame%5=0에서 취득**한다. 부동소수
`sensor_tick=.05`만 사용한 긴 실행의40/60ms 간격 실패는 보존한다. 이 fixture는 native owner
bind/제어 RPC를 호출하지 않으며 parked actors의 physics를 끈다. C++ 검증은 실제 소비 결과의
사후 typed replay다. IPC·차량 제어 연결로 해석하지 않는다.
[실행 근거](../test-plan/evidence/m10_live_perception/README.md)를 따른다.

`--rgb-postprocess enabled`는 [별도 CARLA RGB descriptor](../../profiles/perception-carla-rgb-host-v1.json)의
Low/ClearNoon/frame5 설정과 실제 sensor attribute readback을 검사한다. Geometry640×384/FOV90과
모델/threshold는 같다. 초기 disabled 설정에서 관측한 검은 하늘·HUD 경고가 후속 표본에서 해소되었다.
Low/Epic 진단 수집과 정확도 수치를 모두 보존하며, renderer 품질 전체 수용이나 정확도 개선을
자동 선언하지 않는다. Disabled 경로는 초기 결과 재현용으로 남는다.

Central의 별도 C++ receiver는 승인된 session/model/calibration을 고정하고 schema·identity·원래
expiry·box·score·count·단조 frame/source를 재검사한다. Reject는 current snapshot을 무효로 하며
이전 frame을 fresh로 재발행하지 않는다. 다음 더 새로운 유효 frame은 인지 가용성을 회복할 수 있지만
차량 FAIL_SAFE/permission을 해제하지 않는다. Clock 역행은 새 INIT까지 latch한다.
Accepted snapshot은 `now<expiry`일 때만 읽을 수 있다. 이 receiver는 actuator/제어 권한이 없다.

## Tracking과 downstream

Class별 greedy IoU≥0.3 matching과 최근10frame(정상 주기500ms) 이력을 제공한다.
ID는 session 안에서만 유효하고 새 epoch/clock에서 reset한다. Source gap>100ms에는 기존 track을
버리며 현재 검출되지 않은 물체를 가짜 fresh 검출로 보간하지 않는다. 같은 frame/source 역행을 거절한다.
History에는 실제 관측 원천과 box만 있다. 이미지 속도를 차량 상대 m/s로 해석하지 않는다.

M11은 이 2D 출력만으로 metric trajectory를 만들 수 없다. Localization·metric fusion·보정된 risk·
인지 상실 시 유효 classical 입력의 정의를 추가해야 한다. 기존 상태 `[4,6]` 속도 제안에 2D box나
GT를 0/default feature로 끼워 넣지 않는다. 인지 invalid이면 그 인지를 요구하는 planner도 unavailable이다.

## 검증

[검증 프로토콜](../test-plan/perception-protocol.md)의 단위·고장·Python→C++ replay·실제 ONNX·
CARLA RGB/instance pair와 독립 evaluator를 구분한다. TP/FP/FN@IoU0.5는 visible-instance box
기준이며 COCO mAP와 다르다. 작은/가려진 물체 제외 수를 공개한다. 정확도 수용 threshold는
이번 초기 프로파일에서 미정으로 남기며 측정 결과에 맞춰 threshold를 바꾸지 않는다.

출처: [OpenCV Zoo 모델·license](https://github.com/opencv/opencv_zoo/tree/a74cdfad334b102cbd8daed769fbe1d4cb1c327a/models/object_detection_yolox),
[CARLA instance sensor](https://carla.readthedocs.io/en/latest/tuto_G_instance_segmentation_sensor/).

[Native4K 전처리·live 관측 후속](../test-plan/evidence/m10_native_preprocess_v1/README.md)은 동일 입력과 원래100ms 기한을 유지한다. 실제 공유 GPU의 유효 출력 실패를 보존하며 기본 S/C++640 계약을 교체하지 않는다.

[Native CPU resize·완료 clock 진단](../test-plan/evidence/m10_native_kernel_v1/README.md)은 원래 tensor/100ms/native typed result를 유지한다. 실제27개 fresh 관측은 기존 S/C++640 계약 교체나 주행 허가가 아니다.

## Native4K 명시적 준비와 가용성

[Native startup V1](../../physical_ai/perception/native_startup_v1.py)은 선택형4K owner에
NOT_REQUESTED→PREPARING→READY 단계를 추가한다. 독립 합성 gradient3회를 **센서 처리와
동일한 추론 스레드**에서 수행하며 전체10s 미만·2/3회 각각100ms 미만을 요구한다.
첫 cold call·gradient 생성·실패도 모두 준비 기록에 남기고 센서 분모와 별도로 공개한다.
READY 전에 session/offer를 허용하지 않고 합성 결과는 snapshot에 넣지 않는다.
준비 실패·clock 역행·취소·기한 뒤 완료로 READY를 되살릴 수 없다. READY는 초기화 완료이며
인지 가용성·차량 permission을 뜻하지 않는다. 기존 S/C++640 runtime은 그대로다.

센서100ms 기한은 준비 후에도 원래 source와 offer receipt 양쪽에 배타적으로 적용한다.
완료/발행 수와 consumer의 **유효 조회 수/전체 조회 수**는 다르다. 동일 결과를 유효기간 안에서
여러 번 읽을 수 있고, 모든 추론이 통과해도 다음 결과까지 빈 구간이 생길 수 있다.
[가용성 진단](../../physical_ai/perception/availability_v1.py)은 실제 관측 sample과 원래 age를
세며 보간·기한 연장·가상 fresh frame을 만들지 않는다. 연속 invalid sample의 첫/마지막 시각
차이는 관측 span이고 정확한 연속 outage 시간은 아니다.

Reference20Hz는 SYS-PERF-002에 유지한다.10Hz는 검토 가능한 별도 운영 조건이며 그 자체로
충분/불충분을 결정하지 않는다. 같은 clock·일정 지연·무손실이라는 이상 조건에서 주기P,
지연L, 유효기간D라면 valid 비율은 `min(P,max(0,D-L))/P`다. P=100ms/L=60ms/D=100ms는
40%다. 실제 CARLA에서는 simulation age와 monotonic receipt age를 각각 검사하며 이 공식을
서로 다른 clock 사이에 그대로 대입하지 않는다. [사전 프로토콜](../test-plan/perception-native-startup-v1-protocol.md)을 따른다.


## 실제 비동기 월드 관측

[World async V1](../../physical_ai/perception/world_async_v1.py)은4K 인식용 선택형 실행 경로다.
서버 `synchronous_mode=False`와 물리 `fixed_delta_seconds=0.01`을 함께 사용한다.
카메라·추론·50Hz 관측은 별도 owner이고, 상태는 실제 `world.on_tick` snapshot으로만 갱신한다.
가짜 tick이나 수신 시각으로 다시 찍은 acquisition timestamp를 만들지 않는다.

월드 frame이 건너뛰면 누락을 세고 실제 받은128개 snapshot만 보관한다. 이미지 자체의
frame/source가 관측된 snapshot과 맞아야 추론할 수 있다. 중복·역순 snapshot은 시계를
되돌리거나 수신 기한을 연장하지 못한다. Episode/시간/물리 간격 충돌은 fault로 고정된다.
상태와 결과·관측 시각은 같은 짧은 lock 안에서 읽어 서로 다른 순간의 값을 섞지 않는다.

기존 source+100ms AND offer receipt+100ms에 더해, 마지막 실제 상태의 수신 후100ms가
지나면 결과를 unavailable로 만들고 pending/active generation을 무효화한다. 새 상태가 오면
새 입력을 처리할 수 있지만 과거 결과나 driving permission을 되살리지 않는다. 상태 기한
실패·복귀도 제한된 trace에 남긴다. 차량 제어 연결과 기존 M9 tick/barrier 변경은 별도다.
[사전 기준](../test-plan/perception-world-async-v1-protocol.md)과
[동기/비동기 비교 근거](../test-plan/evidence/m10_world_async_v1/README.md)를 따른다.


## GPU readback와 렌더링 버퍼 비교

[실측 근거](../test-plan/evidence/m10_readback_pool_v1/README.md)는4K/Epic와 원래100ms 기한을 유지한다.
게임 스레드에서 원래 frame/time/pose를 고정하고 completion task가 Sensor 객체에 접근하지 않도록
분리했다. GPU readback 최대3개·trace4096개이며 overflow는 실패다. 원래 flag 없는 경로는 그대로다.
반복 재할당 제거 조건은 camera15.63Hz지만 유효 조회16.10%, 결합 비동기는 유효0%/FAIL이다.
이 opt-in 실험을 기본값이나 주행 허가로 승격하지 않는다. Source574/580·실제600장과 실패를
보존했고 원래 CARLA module로 복원했다. 전체 capture-to-result 지연 단축이 다음 성능 작업이다.


2026-11-11 [4K snapshot 복사](../test-plan/evidence/m10_frame_copy_v1/README.md)와
[main viewport 후속](../test-plan/evidence/m10_viewport_v1/README.md)은 새 opt-in 진단 경로다.
복사 평균14.15→약2.8ms 개선에도 전체 capture→backend 평균 약127–129ms와 camera 약13Hz가 남았다.
GIL을 놓는 복사 동안 실제 SDK Image owner를 pin하고 독립 bytes를 한 번만 공개한다.
120개/4.25GB 사전 할당은 유한 Host 수집 한도이며 배포 queue가 아니다. Stage clock을 분리하되
기존 모델/산술·active1/pending1/current1·원래 source 및 receipt100ms를 유지한다.
Source100ms와 capture-to-result100ms wall은 다르며 이번 실측은 후자를 별도 기록했다.
4K 출력과 Epic은 유지했지만 viewport 변경의 품질 동등성은 미평가다. 기본값은 승격하지 않고
외부 모듈/화면 설정을 복원했다. M10 실시간·새 독립 품질·주행·Jetson 배포는 OPEN이다.


2026-11-11 [2K/4K 소스 비교](../test-plan/evidence/m10_source_compare_v2/README.md)는 opt-in2K typed 경로를 추가했다.
센서는2560×1536 또는3840×2304, 비율5:3/FOV90이고 모델 입력은 같은960×960이다.
2K 전용 타입/후보/schema/box 범위를 검사하며 native resize는 Pillow 입력과 bit-exact다.
서버 비동기10ms·frame%5·실제 on_tick·active1/pending1/current1과 원래100ms 두 기한을 유지한다.
같은 새 readback 모듈에서4K14.56Hz,2K16.88/17.62Hz 및 전체 평균135.49→97.38/93.56ms를 관측했다.
실제20Hz·실제시간1× 수용은 OPEN이다. 개발81장씩의 정밀도/재현율은4K 100.00%/99.22%, 2K 100.00%/100.00%다.
개발 비교는 기존81장 재사용이며 독립 품질·배포 수용이 아니다. Offline 채점시간은 검증/압축 해제를
포함하므로 live latency로 사용하지 않는다. 첫 해상도 거절 FAIL과 공통 도우미 사전 봉인 누락을
명시하고 보충 원본까지 재감사했다. 기본값/차량/ROS를 바꾸지 않았으며 각 Jetson 배포와 보드별
최적화는 후속이다. 원래 모듈과 화면 설정을 복원했다.


2026-11-12 [제한된2K 지연 비교](../test-plan/evidence/m10_latency_2k_v1/README.md)에서 단일 추론 owner가 사용하는 재사용 float32 입력
버퍼를 추가했다. 기존과 입력값이 exact이며 개발81장과 실제300장에서 확인했다. 버퍼는 동기
추론 호출 동안 유효하고 다음 호출에서 덮어쓰므로 owner 밖으로 보관하거나 비동기 backend에
그대로 넘기지 않는다. 실제 평균94.20→91.73ms의 소폭 개선은 실험의3ms 채택 폭에 미달해
opt-in으로 남긴다. 이 수치는 물리적 최소 조건이 아니다. GPU deferred+engine cap100은
127.74ms/유효조회10.53%/fresh 구간 FAIL이므로 기존 읽기 경로를 권고한다. 월드 자체는
계속 비동기다.20Hz를 이번 개선의 필수 조건으로 삼지 않았고 추가 반복 없이 종료했다.
기존 source/receipt100ms·actual snapshot·latest1·모델/해상도를 유지하며 제어/ROS/Jetson
승격은 없다. 원본/실패와636개 사전 소스를 보존하고 외부 모듈/설정을 복원했다.

2K·10Hz 연속 정지 Host 시험은 명시적인 `m10-continuous-stop-host-v1`을 사용한다. 처리 목표 100ms와 장면 수명 200ms, 20ms 제어 요청의 수명과 물리 정지 예산을 개별적으로 검사한다. [인지·제어 경계](perception-render-isolation-v1.md#연속-정지-host-sil-프로파일) · [시간 요구사항](../requirements/timing-requirements.md#m10-2k10hz-host-sil-연속-정지)
