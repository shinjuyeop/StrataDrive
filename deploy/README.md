# Host와 Jetson Orin NX 배포

[시스템 구성도](../docs/architecture/README.md#orin-nx와-host의-분산-실행) · [빌드 선택](#빌드-선택) · [실측 보고서](#m14-실측-보고서) · [M13 실측 보고서](#m13-실측-보고서) · [현재 수용 범위](../docs/project-status.md)

## M14 실측 보고서

[속도별 주행·제동 결과와 분산 실행 비교](m14-results.md) · [40km/h 실시간 시험의 미통과 원인](m14-2-horizon.md)

| 범위 | 보고서 |
| --- | --- |
| 20km/h 실시간 분산 시험 | [정속 제어와 정상 제동, IMU·통신 상실](m14-1-wall20.md) · [독립 전원 확인](m14-1-link-power.md) · [정지 차량](m14-1-wall-obstacle.md) · [횡단 보행자](m14-1-wall-crossing.md) |
| 20km/h 실시간 선행차 | [초기 추적 상실](m14-1-wall-follow.md) · [추종과 정상 정차, 감시 기록 누락](m14-1-wall-tracking.md) · [제어 경계와 엄격 판정 통과](m14-1-wall-control.md) · [기록 재생](../docs/media/carla/README.md#20kmh-분산-실시간-주행) |
| 40km/h 기능 시험 | [40·60km/h 전방 요청 미전달](m14-command-loss.md) · [직선 주행과 정상·보호 제동](m14-2-straight40.md) · [정지 차량, 급감속과 곡선](m14-2-interactions.md) · [Host와 Orin NX의 제어 교환](m14-2-distributed.md) |
| 60km/h 기능 시험 | [단독 주행과 입력 상실](m14-3-straight60.md) · [정지 차량과 급감속 선행차 보호](m14-3-protection.md) · [Host와 Orin NX의 제어 대기](m14-3-distributed.md) · [장거리 깊이 처리 시간](m14-3-depth-scan.md) · [독립 직선과 장거리 영상 한계](m14-3-visibility.md) · [가속 중 위치 추정과 보호 전환](m14-3-localization.md) |
| 저속 Learned 실시간 회귀 | [계획 갱신과 5분 보호 전환](m14-learned-refresh.md) |
| 속도별 계획 성능 | [경로 검색과 독립 검사 시간](m14-planner-latency.md) |
| 40km/h 시험 준비 | [노선과 정지 거리](m14-sight-distance.md) · [관측 실패 분석](m14-2-coverage.md) · [Orin 영상 비교](m14-2-camera-views.md) · [2K 깊이 전달 지연](m14-2-depth-handoff.md) |
| 20km/h 기본 동작 | [직선과 정차](m14-1-straight20.md) · [보호 제동](m14-1-protection.md) · [저속 곡선](m14-1-curve.md) |
| 20km/h 교통 상황 | [정지 차량](m14-1-stopped-car.md) · [횡단 보행자](m14-1-crossing.md) · [정속 선행차](m14-1-follow.md) · [선행차 감속](m14-1-braking.md) |
| 20km/h 분산 실행 | [Host와 Orin NX](m14-1-distributed.md) · [명령 전달 시간](m14-1-timing.md) |
| 사전 검토 | [노선과 제동 계획](m14-0-route-study.md) |

## Host와 Target의 책임

| 실행 위치 | 역할 |
| --- | --- |
| Host PC | CARLA 월드와 카메라를 실행한다. 단일 Plant가 실제 적용할 명령을 검사하고 차량 운동, 액추에이터와 EV 에너지를 정산한다. 센서·명령·물리 결과를 기록한다. |
| Jetson Orin NX | 인지·위치 추정·주행 계획과 Central, Front/Rear Zone, 하위 ECU를 실행한다. 원래 관측 시각과 명령 만료를 유지한다. |
| 연결과 감시 | 센서, 제어 명령, 물리 응답과 감시 기록을 구분한다. 세션, 원천 프레임, 승인된 계획과 물리 적용 시각을 대조한다. |

**실행 목적에 맞는 구성을 선택한다.** 기본 회귀에는 [Host 개발 빌드](../README.md#시작하기)를 사용한다. 기능 재현은 [분산 시뮬레이션](m13-functional-sil.md), 저속 실시간 측정은 [M13 실행 조건과 재현 절차](m13-24-active-endurance.md#재현)를 따른다. 원본의 경로, 빌드 옵션과 시험별 설정은 각 보고서에 있다.

## M13 실측 보고서

[저속 주행·입력 상실·장시간 시험](m13-24-active-endurance.md) · [수치와 해시](m13-24-active-endurance.json) · [시간 계약](../docs/requirements/timing-requirements.md)

| 조사할 내용 | 관련 실험 |
| --- | --- |
| 실행과 기록 | [저속 운용](m13-operating-runtime.md) · [장시간 저장](m13-endurance-runtime.md) · [Host 종료 감사](m13-host-audit.md) · [분산 기능 SIL](m13-functional-sil.md) |
| 제어 권한과 연속성 | [AI 통합](m13-active-runtime.md) · [저속 계획](m13-active-continuity.md) · [명령 배분과 물리 인계](m13-20-controller-handover.md) · [연속 제어와 단독 적용의 구분](m13-23-active-continuity.md) |
| Classical 주행 | [인계](m13-1-active-handoff.md) · [30초 반복](m13-1-classical-repeat.md) · [감속·재출발](m13-2-active-mission.md) · [보호 전환](m13-3-active-dispatch.md) · [병렬 계획](m13-7-concurrent-planning.md) |
| Learned 선택과 복귀 | [명령 전환](m13-8-active-handover.md) · [입력 이력](m13-9-learned-handover.md) · [만료 경계](m13-10-learned-dispatch.md) · [명령 갱신](m13-15-learned-renewal.md) · [Classical 복귀](m13-16-classical-recovery.md) |
| 추론과 입력 준비 | [대기 한도](m13-11-learned-timing.md) · [CPU 시간](m13-12-learned-worker.md) · [중복 자세](m13-13-learned-continuity.md) · [30초 주행](m13-14-learned-preparation.md) |
| 영상과 측면 구조물 | [단발 검출](m13-4-side-surface.md) · [RGB 복원](m13-17-rgb-restore.md) · [연속 검출](m13-18-divider-planning.md) · [영상 처리 지연](m13-19-camera-scheduling.md) |
| 자세와 물리 응답 | [장면 교체](m13-5-pose-pipeline.md) · [적용 확인](m13-6-physical-handoff.md) · [입력 전달과 시계](m13-21-input-pipeline.md) · [NX 계획 요청](m13-22-pose-delivery.md) |

## M12 배포와 실측

[배포 환경](m12-0-orin-nx.md) · [ARM64 의존성](m12-1-orin-nx.md) · [런타임 인수](m12-runtime-qualification.md) · [독립 검토](m12-review.md)

<details>
<summary>이전 배포 구성과 비교 실험</summary>

- **연산과 영상** — [최적화 실측](m12-1b-orin-nx.md) · [전송·모델 후보](m12-1c-orin-nx.md) · [M11 기능 기준](../docs/test-plan/m11-functional-protocol.md)
- **분산 기능** — [기본 실행](m12-2-orin-nx.md) · [정산](m12-2b-orin-nx.md) · [비동기 통합](m12-2b-continuation-orin-nx.md) · [종료](m12-2b-closeout-orin-nx.md)
- **실시간 실행** — [분리 ECU](m12-2r-orin-nx.md) · [v3 인수](m12-v3-acceptance.md) · [지속 운용](m12-lifecycle-endurance.md) · [기준 재설정](m12-runtime-rebaseline.md) · [이전 렌더링 조건](m12-render-fence.md)
- **동시 부하** — [M12-4 실행 조건](m12-4-runtime.md) · [정차와 카메라](m12-4-stationary-shadow.md) · [연속 AI 실행](m12-4-continuous-ai.md)

</details>

## 빌드 선택

| 용도 | 실행 |
| --- | --- |
| Host 개발·회귀 | `cmake --preset host-test`, `cmake --build build/host-test`, `ctest --test-dir build/host-test --output-on-failure`. GoogleTest 1.11.0을 사용한다. [M14 Python 회귀](m14-results.md#회귀-시험과-재현)에는 별도 대상 `m14_route_probe`가 필요하다. |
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

아래 자산과 Host 실행 절차는 M11의 2K·10Hz 카메라, 4204 디코더, 50Hz 제어기 기준을 재현한다. M13 저속 실시간 시험의 960×576 영상, 4302 모델, 100Hz 제어기 설정은 [운영 프로필](m13-24-active-endurance.md#회귀와-운영-프로필)에서 확인한다.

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

M12 초기 계측은 보드의 15W 전원 모드를 기준으로 했다. Target provider·모델 실행,
네트워크 transport 및 서비스 종료는 [M12 단계별 종료 기준](m12-0-orin-nx.md#m12-단계별-구현과-종료-기준)에 따라 검증한다.
