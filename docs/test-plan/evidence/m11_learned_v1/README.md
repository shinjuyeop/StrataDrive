# M11-4 Temporal Learned Planner 검증

**M11-4 CLOSED — Temporal Learned Planner Functional Integration**

기준은 `df08b609`의 Classical Planner다. 공식 판정 분모와 종료 조건은
[M11 프로토콜](../../m11-functional-protocol.md)을 따른다.
[Native 인터페이스](../../../interfaces/learned-planner.md) · [수집 전 등록](acquisition-manifest.json)

## 데이터 경계

| Split | Map·도로 | 등록 episode | 직선 / 곡선 / 정지 차량 / 보행자 / 선행 차량 |
| --- | --- | ---: | --- |
| Train | Town04_Opt 41·45 | 48 | 10 / 10 / 9 / 10 / 9 |
| Validation | Town05_Opt 38·19 | 16 | 2 / 2 / 2 / 8 / 2 |
| Independent | Town06_Opt 54·33 | 16 | 2 / 2 / 2 / 8 / 2 |

전용 수집은 M7 소유 서버, D-FINE-M 960 CUDA, RGB+Depth 2560×1536 / 10Hz,
EKF·IMU 100Hz와 기존 Wheel/Actual, 10ms 물리 실행 및 2.0m/s 이하의 Classical 제어를 쓴다.
각 서버는 별도의 RPC·stream 포트를 사용한다. `--reuse-worlds`는 같은 소유 프로세스에
호환 실행 레시피를 연속 배정하고 매 episode 사이에 CARLA 월드를 다시 로드한다. 새 월드 ID,
초기 actor 상태, 독립 센서 바인딩, solver 정산, actor 정리 및 설정 복원을 확인한다.
동시 수집에서는 월드 로드 구간을 직렬화하고 로드 대기와 실제 로드 소요 시간을 기록한다.
등록은 XODR·경로·객체 동작·seed의
해시와 케이스별 원본을 고정한다. 분할 검사에서 road/route·actor script·seed·episode 및
RGB·Depth raw frame의 해시를 비교한다. 원본 경로는 로컬 `/e/StrataDrive-m11-4`이며,
Git에는 등록·실행 요약·그림을 보존한다.

파일럿은 기존 M11-3 nominal 10 episode를 seed 11/29로 나누고, 2,328개 계획의 native
deterministic replay와 12행 window를 검증한다. 파일럿 seed 29의 test split 명칭은
`pilot-validation`이다. 정식 세 split에서 이 파일럿을 제외한다.
[파일럿 원본 위치](../m11_classical_v1/README.md)

학습 feature는 release마다 원본 IMU·EKF·가용력과 당시 수용했던 scene에서 생성한다.
정규화는 Train의 mask 유효값으로 계산하며 값과 mask 연산을 FP32 ONNX 모델에 넣는다.
Checkpoint는 Validation에서 네 정량 기준을 모두 충족한 epoch를 우선하고 같은 충족 여부에서는
Validation loss가 가장 낮은 epoch를 선택한다.
Teacher 궤적 및 목표 속도는 12행이 유효한 release의 지도학습 label이다.
수집 원본은 Classical 보호 전환 뒤의 물리·센서 기록까지 보존한다. Teacher label에는
기존 게이트가 수용한 release만 포함하며, 제외한 구간도 episode별 기록에서 확인할 수 있다.
위험 label은 별도 GT로 산출한다. 현재 실측 속도를 2초 유지하는 경로 위에서 ego 평면
외곽을 1m씩 팽창하고, 실제 target의 미래 OBB와 원본 10ms 표본 및 양 끝 경계에서
SAT로 교차를 검사한다. 2초 이후까지 원본이 있는 release만 위험 label 분모에 넣는다.

## 재현

Bash에서 저장소 루트를 사용한다. `$PY`에는 Python 실행 파일을, `$ORT_ROOT`에는
1.23.2 Native 헤더와 `libonnxruntime`를 둔다. Host 버전은
[의존성 파일](../../../../physical_ai/learned_planner/requirements.txt)에 고정한다.

```bash
cmake -S . -B build/m11-learned/native -DCMAKE_BUILD_TYPE=Release \
  -DSTRATADRIVE_M7_FUNCTIONAL_TESTS=ON -DSTRATADRIVE_M7_CONTRACT_TESTS=ON \
  -DSTRATADRIVE_LEARNED_PLANNER_ORT=ON -DSTRATADRIVE_ORT_ROOT="$ORT_ROOT"
cmake --build build/m11-learned/native --target m7_wheel_shadow m11_classical_replay m11_learned_infer
export PYTHONPATH=".:tests/integration/carla"
tools=build/m11-learned/native/tests/integration/carla/m7_1f
raw=/e/StrataDrive-m11-4
replacement="$raw/evaluation-supplement-33017"
"$PY" -m physical_ai.learned_planner.train prepare build/m11-learned/formal-dataset \
  --collection "$raw" --replay "$tools/m11_classical_replay"
"$PY" -m physical_ai.learned_planner.train fit build/m11-learned/formal-dataset build/m11-learned/formal
"$PY" -m physical_ai.learned_planner.train export build/m11-learned/formal --revision 4202
"$PY" -m physical_ai.learned_planner.train seal build/m11-learned/formal "$raw" \
  --replay "$tools/m11_classical_replay" --evaluation-replacement "$replacement"
"$PY" -m physical_ai.learned_planner.train evaluate build/m11-learned/formal build/m11-learned/formal-dataset \
  --collection "$raw" --replay "$tools/m11_classical_replay" --evaluation-replacement "$replacement"
"$PY" -m physical_ai.learned_planner.parity build/m11-learned/formal "$tools/m11_learned_infer" --scope independent
```

수집 재현은 `tests/integration/carla/m11_collection.py freeze`에 등록 profile, 새 저장 경로,
CARLA 0.9.16 map XODR 디렉터리를 넘긴다. 이어지는 `collect`에는 기존 Unreal·CARLA source·
Python·M7 fixture·Classical binary·D-FINE·manifest 경로를 넘긴다.
보행자 원본을 재생성하려면 M11-3의 유한 walker fixture가 필요하다.
재수집 시 `--retry-failed`는 보고서가 남은 실패 시도를 별도 보관하고, 완료된 episode를 재사용한다.
디스크 경합으로 월드 준비가 600초를 넘긴 재시도에는 `--startup-seconds 1200`을 사용할 수 있다.
이 옵션은 시뮬레이션 시작 전의 wall-clock 대기에 적용된다.
[수집 profile](../../../../profiles/m11-learned-collection-v1.json) · [보행자 fixture 계약](../m11_classical_v1/README.md)

Opt-in Native binary를 기존 `m7_1o_run.py`의 `--native-actual`에 지정하고
`--learned-shadow RUN/native.manifest`를 추가하면 실제 CARLA shadow를 실행한다.
같은 도구의 `shadow RUN OUTPUT TRIAL...`로 원본 feature·시각·추론 출력을 감사한다.
`--replay`와 `--fault-replay`에는 앞에서 만든 `m11_classical_replay`를 넘긴다.
Matplotlib가 설치된 Host Python에서 다음 명령으로 비교 그림을 다시 만든다.

```bash
python3 -m physical_ai.learned_planner.report build/m11-learned/formal \
  build/m11-learned/formal-validation-shadow.json formal.png
```

## 파일럿

| 비교 모델 | 완전한 검증 history | ADE p95 | FDE p95 | 목표 속도 MAE |
| --- | ---: | ---: | ---: | ---: |
| GRU | 1,109 | 0.119m | 0.242m | 0.027m/s |
| MLP | 1,109 | 0.136m | 0.292m | 0.023m/s |

기존 seed 29에서는 미래가 보존된 989개 label 중 위험 양성이 0건이었다.
GRU는 92,725 parameter이고 FP32 ONNX는 486,751B다. 1,109개 평가 입력과 고정 경계
6개에서 PyTorch 대비 Python/C++ ORT 최대 차이는 9.54×10⁻⁷이었다.
[세부 결과](pilot-results.json) · [궤적·오차·손실·게이트 그림](pilot.png)

기존 다섯 시나리오 원본의 Native replay에서 완전한 입력 1,109개 중 1,012개(91.25%)를
기존 게이트가 수용했다. 선행 차량 추종에서 clearance 86개와 coverage 11개를 거절했다.
학습된 궤적이 정지 궤적을 충분히 모사하지 못한 예와 위험 점수 0에 가까운 경우를 함께 보존했다.

실제 CARLA 직선 shadow에서 warmup 11개 이후 205개 중 204개를 수용했다. Native에서
다시 생성한 216개 원본 행과 수용된 204개 추론 출력을 Python 재생과 비교했으며 최대 차이는
모두 0이었다. 기한 내 C++ 추론 wall p95는 1.640ms였다. 폐기된 첫 추론 한 건은
실제 실행 368.556ms, 큐 진입부터 완료까지 650.138ms였으며 원래 sequence 12로 기록했다.
Classical 권한 trace 1,080 tick을 확인했다.

첫 실제 실행은 다음 물리 프레임이 대기 중인 원본 IMU를 덮어 shadow 후보가 전부 누락됐다.
추정 pose와 해당 IMU의 원본을 같은 큐에 보존하도록 수정해 다시 실행했다.
원본 두 실행과 seed별 replay 위치는 [결과 파일](pilot-results.json)에 있다.

## 정식 학습과 Validation

Train 48개에서 8,981개, Validation 16개에서 3,070개의 유효한 12행 입력을 확보했다.
Train의 위험 양성·음성은 216개·7,805개이며 Validation은 207개·2,647개다.
2초의 원본이 부족한 위험 label은 각각 960개·216개로, 모사 학습에는 포함하고 위험 loss에서는 제외했다.
정규화와 위험 양성 가중치는 Train에서 계산했다. GRU와 MLP는 같은 seed 4211 및 24 epoch로
학습했다.

| 선택 모델 | Epoch | Train loss | Validation loss | ADE p95 | FDE p95 | 목표 속도 MAE | Risk ROC-AUC |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| GRU 4202 | 2 | 0.02940 | 0.10791 | 0.195m | 0.395m | 0.024m/s | 0.985 |
| MLP | 6 | 0.01961 | 0.06288 | 0.213m | 0.467m | 0.017m/s | 0.996 |

초기 GRU 4201은 Validation loss 0.10746으로 선택됐으나 ADE p95 0.333m 및 FDE p95 0.815m로
Validation 확인에서 제외했다. 기준 충족을 우선하는 선택 규칙으로 같은 학습을 재현해 GRU 4202를
확정했다. 모델 선정까지 독립 평가의 수집 완료 증빙만 확인했다.

GRU 4202의 Validation Native replay는 준비 이후 3,072개 중 2,912개(94.79%)를 수용했다.
거절은 clearance 152개, coverage 7개, deadline 1개였다. Python과 Native의 원본 입력과
ONNX 출력은 검사한 행에서 모두 일치했다. F02 곡선의 ADE·FDE p95는 0.788m·1.904m였다.
최대 FDE 2.399m인 `validation-f02-01`의 release `302302650747ns`에서 2초 뒤 속도는
Teacher 0.044m/s, Learned 1.979m/s였다. 기존 게이트가 clearance 사유로 해당 계획을 거절했다.

## 독립 평가 수집 복구

최초 `evaluation-f02-00`은 첫 계획 직전 GNSS 이상치(NIS 9.742)가 거절돼 마지막 유효 GNSS가
190ms 오래된 상태였다. EKF는 `Degraded/GnssAge`, Classical은 `Input`으로 판정했다.
같은 seed의 새 CARLA 실행에서도 첫 release가 거절돼 두 원본에 유효한 Teacher 궤적이 없었다.
최초 원본은 `attempts/evaluation-f02-00/zero-teacher-history`, 같은 seed의 재수집 원본은
`evaluation/evaluation-f02-00`에 보존했다. 최초 두 봉인과 중단 로그도 모델 보관 경로에 남겼다.

등록된 전체 seed 다음 값인 33017을 선택해 같은 곡선·시작점·센서 및 시뮬레이션 조건을
수집 전에 등록했다. `--evaluation-replacement`는 훈련에 사용한 입력 manifest와 이 보충 등록을
각각 봉인한다. 정규화, checkpoint와 정량 판정 기준은 고정했다. [보충 등록](evaluation-supplement-manifest.json)

보충 실행은 Teacher 계획 18개를 기록했다. 11개 warmup을 제외한 7개를 평가에 포함했다.
다른 F02 episode의 205개를 합쳐 곡선 평가 분모는 212개다.

## 봉인된 독립 평가

16개 episode의 유효한 12행 입력 2,851개에서 Classical Teacher를 재생했다. 위험 label은
양성 247개, 음성 2,404개였고, 미래 2초가 부족한 200개는 위험 채점에서 제외했다.
GRU 4202는 독립 평가의 네 정량 기준을 모두 충족했다.

| 모델 | ADE p95 ≤0.30m | FDE p95 ≤0.60m | 목표 속도 MAE ≤0.25m/s | Risk ROC-AUC ≥0.70 | Yaw MAE | 궤적 속도 MAE |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| GRU 4202 | 0.211m | 0.518m | 0.024m/s | 0.99788 | 0.0030° | 0.061m/s |
| MLP | 0.161m | 0.403m | 0.016m/s | 0.99791 | 0.0024° | 0.053m/s |

이 독립 세트에서 MLP의 궤적 및 속도 오차가 더 작았다. 봉인된 GRU 4202를 Native 검증에
사용했다. 독립 평가의 GRU는 anchor와 가감속·적분 위치 단계 검사에서 위반 0/2,851개였다.
보행자 조건의 ADE·FDE p95는 0.479m·1.104m였다. 이 조건의 큰 오차와 Validation의 곡선
감속 실패를 M11-5 시나리오 검증에 이어서 사용한다.

| GRU 시나리오 | 유효 입력 | ADE p95 | FDE p95 | 목표 속도 MAE |
| --- | ---: | ---: | ---: | ---: |
| F01 직선 | 410 | 0.001m | 0.006m | <0.001m/s |
| F02 곡선 | 212 | 0.001m | 0.006m | <0.001m/s |
| F03 정지 차량 | 318 | 0.187m | 0.433m | 0.011m/s |
| F03 보행자 | 1,101 | 0.479m | 1.104m | 0.026m/s |
| F04 선행 차량 | 810 | 0.173m | 0.499m | 0.046m/s |

GRU는 92,725 parameter이고 FP32 opset 17 ONNX는 486,751B다. 동일 평가 입력 2,851개와
고정 경계 입력 6개에서 shape·dtype·finite 조건을 확인했다. PyTorch와 Python·C++ ORT의
최대 차이는 9.54×10⁻⁷이었다. Python ORT와 C++ ORT의 최대 차이는 0이었다.
C++ CPU 단독 반복의 추론 지연은 중앙값 0.325ms, p95 0.338ms, 최대 0.596ms였다.

## 실제 CARLA Native shadow

| 조건 | Warmup | 수용 / 판정 | p95 wall 추론 | Classical 권한 tick |
| --- | ---: | ---: | ---: | ---: |
| F01 직선 · seed 11 | 11 | 205 / 205 (100%) | 0.986ms | 1,080 |
| F04 선행 차량 · seed 29 | 11 | 295 / 405 (72.84%) | 0.969ms | 2,080 |
| 합계 | 22 | 500 / 610 (81.97%) | | 3,160 |

F04의 110개 게이트 거절은 clearance 95개와 coverage 15개였다. 두 실행에서 원본 입력 632행과
추론 출력 610개가 Python 재생과 일치했다. Classical 권한 밖으로 나간 제어 trace와 wall 기한을
넘겨 폐기된 완료는 0건이었다. Simulation-time의 release+10ms admission 및 원본 scene 기반
expiry를 감사했다. 위 수용률은 shadow 후보의 게이트 수용률이다. M11-5의 Learned 실제 사용률
≥90%와 F01~F07 폐루프·fallback 수용은 별도 실행으로 검증한다.

Validation 오류 재생에서 timeout, 늦은 admission, stale scene, 잘못된 epoch·clock 및 모델 부재에
따른 수용은 0건이었다. 독립 tensor 검증에서 잘못된 모델 해시, shape, NaN, 범위 위반, 모델 로드
실패와 추론 예외를 거절했다. 부하 중 지연 발생 기록은 파일럿 원본에 남겼다.

## 회귀

CARLA 종료 후 기본 Host CTest 1,723개 중 1,722개가 통과했다. 유일한 실패는 기준 커밋에서
재현한 `M4AsyncRuntime.TransportTraceCorrelatesOriginalAuthorityWithoutChangingPhysicalResponse`다.
수집과 병행한 두 실행에는 M4 wall-clock 실패가 각각 한 건 있었고, CARLA 종료 후에는 해당
wall-clock 시험이 모두 통과했다. 영향 범위 CTest 85개, ORT 활성 빌드의 기능·Wheel 시험
88개와 Python 데이터 시험 4개가 통과했다. 로그는 모델 보관 경로의 `regression`에 있다.

## 근거와 재사용

- 수집한 80개 episode는 RGB·Depth 14,430쌍을 포함한다. 각 seed의 실제 capture, Teacher release,
  평가 분모 및 원본 디렉터리를 기록했다. [Episode 기록](episode-ledger.json)
- 모델·봉인 해시, 학습 곡선, 독립 결과, 경계·고장 결과, Native 수용 및 대표 실패 사례를 함께
  보관했다. [정식 수치](formal-results.json) · [궤적·속도·손실·ROC·게이트 그림](formal.png)
- 전체 원본은 `/e/StrataDrive-m11-4`, 모델과 봉인은 `/e/StrataDrive-m11-4/models/formal`이다.
  F01·F04 실제 기록은 `shadow/formal-f01-native-1` 및 `shadow/formal-f04-native-1`에 있다.
- M11-5는 revision 4202 `native.manifest`와 [Native 계획 계약](../../../interfaces/learned-planner.md)을
  사용한다. F04 clearance·coverage와 F03 보행자 감속을 확인하고, Learned 실제 권한·Classical fallback·
  보호 정차의 시각과 실행 lineage를 검증한다.
