# M13 저속 AI 주행과 실시간 권한 통합

기준 소스는 `8d5590b1`이다. 기능 모드는 10ms 논리 물리 스텝으로 실행한다. 실시간 후보는 생성된 `operating-v1`·`service-v2`의 독립 Central·Front·Rear·Leaf와 Watchdog을 사용한다. 기존 운영 비교는 100Hz Controller를 사용한다. Active 후보는 별도 Planner, 50Hz Controller와 기존 100Hz 물리·Zone·Leaf를 사용한다. Learned는 20Hz 입력 이력을 사용하며 Classical 후보는 실제 장면과 승인 상태에 따라 실행한다. 기존 camera·Perception은 10Hz이며 후보 GNSS는 20Hz다. [기존 기능 인수](m13-functional-sil.md) · [운영 기준](m13-host-audit.md)

## Town04의 목표와 안전 상한

이전 5분 후보의 60~120초 원본에는 같은 Planner release로 비교할 수 있는 Classical 1,200건이 있다. Classical 궤적의 100ms 속도 평균은 0.324m/s, 1초 속도는 1,200건 모두 0.50m/s였다. 845N의 가용 구동력과 200N의 최대 추정 부하로 계산한 가용 가속도는 약 0.331m/s²였다. 기존 100~200ms 속도점은 현재 차량 속도에서 매번 다시 출발했다.

Classical 후보는 자유 경로에서 이미 승인된 1초 궤적 속도를 진행 목표로 사용할 수 있다. 현재 목표, 관측된 속도 상한, 실제 여유 거리, 감속 계획과 강제 정차를 확인한다. Speed Governor는 가용력을 이용해 목표까지 가는 속도 증가를 제한한다. 원래 입력과 PlanGate의 검사, 승인된 조향 목표, 만료를 적용한다. 같은 원본 1,200건의 네이티브 재생에서 궤적·판정은 일치했고 제어용 참조는 모두 0.50m/s였다. 이 비교는 재생이며 물리 속도 추종은 별도로 측정한다.

Learned가 실제 선택된 기록 2,025건의 평균 2초 지점 속도는 0.007m/s였다. 저장한 공식 GRU 학습 8,981개 창과 검증 3,070개 창에는 0.50m/s 이하 경로 상한이 없었다. 두 분할의 실제 경로 상한은 1.50~2.00m/s였다. 좁은 저속 상한에서 4204가 감속하는 현상은 단기 참조 차이만으로 설명되지 않는다. 모델의 속도 출력은 원래 독립 검사를 적용한다.

Town04 60초 실측 `classical-cruise-3`은 논리 물리 6,000구간을 완료했다. 초기 정속 Wheel 평균은 0.501m/s, 감속 정속은 0.300m/s, 재출발은 0.508m/s였다. 정차 유지 3초 동안 Wheel 속도와 토크 0, 실제 제동압 100kPa를 기록했다. 선언한 정속·감속·정차·재출발 네 구간에서 각각 3초 연속 목표 대역을 충족했다. 후반 0.5m/s에서 차체 속도 평균 절대 오차는 0.00059m/s, 전체 실제 진행 거리는 20.34m, 횡오차 p95는 0.0248m였다. 보호 전환은 0건이며 원본 Classical 판정 1,156개가 ARM64 재생과 일치했다. 전체 solver·EV 정산 6,000개와 CAN/SOME-IP 원본 감사가 통과했고 CARLA·Host Plant·NX·보관 종료 코드는 모두 0이었다. [기계 판독 결과](m13-active-runtime.json)

첫 시도는 새 NX 경로에 결과 디렉터리가 없어서 시작하지 못했다. 두 번째 시도는 다른 빌드의 Host Plant를 사용해 Actuation 열거형에서 거부됐고 물리 영수증은 0건이었다. 세 번째 시도에서 검증 소스로 Host와 NX를 각각 빌드해 실행했고 두 실패 원본도 E에 보관했다.

## 기능 SIL 처리량과 EV 원장

이전 14,000스텝 원본에서 센서 및 Native 왕복 구간은 벽시계 평균 197.8ms로 전체의 61.8%였다. NX에서 Native 입력 수신부터 결과 준비까지는 평균 103.4ms였고 Plant의 영구 기록이 이 구간에 포함된다. CARLA advance 요청부터 완료 영수증까지는 21.8ms였으며, 그 이후 증거 및 기록 처리는 53.1ms였다. 영상 1,400쌍의 NX 전처리·추론·후처리는 공급된 쌍당 평균 239.7ms였다. 일부 측정은 서로 포함 관계다.

`STRATADRIVE_M13_FUNCTIONAL_LEDGER_ROOT`는 EV 원장만 빠른 Host 디스크에 둔다. 원래의 강제 동기화와 보호 동작을 적용한다. Plant와 CARLA 종료 후 영수증·커밋·ACK를 E 볼륨에 복제하고 체크섬을 비교한 뒤 임시 원장을 회수한다. 영상, 원래 solver trace와 NX 보관본은 처음부터 E 볼륨에 둔다.

실시간 관찰용 `tail`이 NX의 이미 전송된 임시 블록 회수와 겹치면 관찰 로그에 공백이 생길 수 있다. Host 증거 전송본은 원본의 오프셋·길이와 해시를 검증한다. 종료 및 대조 후 `telemetry.jsonl`은 검증된 `nx/telemetry.jsonl`을 가리키며, 별도 관찰 로그는 `telemetry-live.jsonl`로 보관한다.

| 실제 20Hz GNSS 곡선 | 물리 RTF | EV 영구 기록 p50 | p95 | 물리·EV 정산 | Learned 적용 |
| --- | ---: | ---: | ---: | ---: | ---: |
| `learned-f02-gnss20`, E 원장 | 0.03127 | 61.741ms | 89.607ms | 1,300 | 507/512 |
| `f02-nvme-v4`, NVMe 원장 | 0.05168 | 13.884ms | 15.835ms | 1,300 | 507/512 |

두 실행에서 보호 전환은 0건이었다. RTF는 1.65배였다. 전체 비교에는 Host의 NVIDIA 버전과 재부팅에 따른 캐시 상태 차이가 있다. 새 케이스는 580.196 드라이버로 실행했다. 초기에는 과거 580.178 사용자 라이브러리와 현재 커널 드라이버의 조합 때문에 CARLA가 Vulkan 물리 장치를 열지 못했다. 시험 실행 환경에서만 시스템 Vulkan 라이브러리와 ICD를 지정해 복구했다.

## 실시간 AI 권한과 감시

원본 GNSS·IMU와 실제 Wheel 영수증을 영상 처리와 별도로 전달한다. 활성 모드에서 입수한 원래 pose와 Metric 장면을 계산하는 공통 M11 PlanGate 및 Supervisor가 후보를 승인한다. Central은 독립된 비동기 수신 경로에서 최신 승인과 실제 Pose, 현재 가용력을 읽는다. 로컬 수신기는 세션과 송신 소유자, 원래 시각, 힘, 조향 목표, 적용 여유를 검사한다. 원래 만료까지의 인계만 허용하며 Authority를 얻은 Controller 요청은 기존 Central → Zone → Leaf → Plant 경로를 사용한다. 계획 지연과 보호 판단은 독립 계측한다.

wall-clock GNSS 후보 `STRATADRIVE_M13_WALL_GNSS_HZ=20`은 원본 5개 물리 프레임마다 GNSS를 얻는다. 예측 입력 발행 작업은 다음 실제 GNSS의 정해진 수신 창을 적용한다. EKF의 NIS 검사, 원래 150ms 자세 사용 및 250ms 상실 경계를 적용한다. 10Hz 비교는 기존 설정을 사용한다.

Town04 60초 기능 시험은 실제 GNSS 1,200개를 50ms 간격으로 기록했다. 검증 구간의 2,890개 Controller release에서 모두 유효한 pose를 기록했고, 독립 ActorSnapshot 대비 위치 p95는 0.030m, 방위 p95는 0.475°, 속도 p95는 0.00358m/s였다. 단일 GNSS 이상치와 연속 누락의 실측 및 ARM64 재생은 이전 검증과 별도로 추적한다. [GNSS 이상치와 원래 만료 검증](m13-functional-sil.md#town04-5분-기능-운행-후보)

첫 분리 프로세스 Classical 후보 `aim13c2`는 50ms 간격의 실제 GNSS 원본 1,199개를 확인했다. 네이티브 Planner 승인 27건이 출력됐으나 첫 이동 시점에 Central의 권한 확인을 통과한 요청은 0건이었다. 원본 보호 첫 스텝에서 0Nm가 적용됐고 이후 정차 상태가 유지됐다. 이 회차는 wall-clock Active 주행 미수용이다.

| 실제 60초 수집 회차 | 구간과 구성 | 원본으로 확인한 Active 적용 | 최초 보호 경계 |
| --- | --- | --- | --- |
| `aim13c2` | Town04 곡선, 영상 감사용 주차 차량 | 요청 0건, 물리 0프레임 | 첫 출발에서 승인 권한 없음 |
| `aim13c3` | 같은 경로, 초기 정차 상태에서 승인 대기 | Classical 요청 2건, 물리 3프레임 | 기존 후보 만료까지 4.77ms, 다음 10ms 승인 불가 |
| `aim13c4` | Town04 곡선 자유 주행, 원본 영상·pose 선행 전송 | Classical 요청 1건, 물리 1프레임 | 원래 장면 만료까지 약 5.7ms |
| `aim13l1` | Town06 직선 자유 주행, Learned 모드 | Classical fallback 요청 2건, 물리 3프레임 | 다음 10ms를 덮을 계획 권한 없음 |
| `aim13c5` | Town06 직선, 장면 준비와 권한에 따른 Classical 실행 | Classical 요청 3건, 물리 5프레임 | 기존 장면까지 5.36ms, 다음 장면이 기존 만료보다 17.47ms 늦게 준비됨 |
| `aim13c6` | 같은 직선, 입력 대기 중 계획 시도 제한을 적용하지 않음 | Classical 요청 1건, 물리 1프레임 | 계획이 pose 455를 먼저 가리켰고 당시 송신을 확인한 pose는 454였음 |
| `aim13c7` | 같은 직선, 원본 pose를 먼저 송신 | Classical 요청 4건, 물리 6프레임 | 새 계획 준비 후 기존 명령 만료와 다음 50Hz Controller 실행 사이에서 Central Allocation `RequestLost` |
| `aim13c8` | 같은 직선, 카메라 70ms 시험 | Classical 요청 3건, 물리 5프레임 | 해당 계획 만료까지 5.83ms로 다음 물리 구간 승인 불가 |

각 회차에서 실제 물리 프레임과 P05 parent를 대조했다. Planner 권한을 실제 제어 명령과 연결했으며 이 권한으로 움직인 속도는 0.05m/s 이하였다. 기록한 60초에는 보호 정차 유지가 포함된다. 실시간 Classical·Learned 정상 운행과 정차·종료는 미수용이다.

20Hz GNSS와 조기 메타데이터를 사용한 곡선 `aim13c4`의 600쌍에서 영상 추론 단계의 p50/p95/p99는 41.02/41.73/42.74ms, 네이티브 Metric은 4.30/5.33/7.21ms였다. `aim13c3`, `aim13c4`, `aim13l1`의 첫 보호 영수증은 토크 0Nm를 기록했다. 첫 영수증에서 실제 제동압 1MPa까지 184.04~184.56ms였고 이 기간 이동은 없었다. 세 회차의 보호는 실제 0.05m/s 이하 출발 구간에서 발생했다.

`aim13c3` 최초 경계 직전의 원본 장면은 사용 가능해질 때까지 노출 후 106.46ms가 지났다. Active 전송은 압축한 RGB·Depth 뒤 원래 pose 및 물리 메타데이터를 곧바로 넣는다. NX가 네이티브 Metric 승인을 만든 뒤 현재 원본 물리 시각으로 검증하면 Planner에 제공한다. Host의 관찰 확인은 증거로 남긴다. `aim13c3`과 `aim13c4`에서 주행 허용 중 대조할 수 있던 원본 16개의 노출→NX 네이티브 장면 p50은 94.57→89.38ms, 최대는 111.14→95.89ms였다. 주차 차량 사용 여부도 달라 전송 변경만의 효과로 해석할 수 없다. `aim13c4`의 실제 다음 장면은 Planner 입력에서 해당 50ms release보다 늦게 이용 가능했다.

직선 Learned의 네이티브 Planner 완성 시간 중앙값은 해당 슬롯 성공 17건에서 5.74ms 수준이었다. 네이티브 PlanGate가 승인한 이 17개 후보의 2초 전방 위치는 0.016~0.078mm였다. Supervisor의 조향 목표 최소 전방 거리 0.1m를 충족하지 않아 실제 선택은 모두 Classical이었다. 운영 Learned 완료는 유효한 저속 모델 후보와 끊김 없는 Classical 인계가 모두 필요하다. 기존 기능 SIL에서 검증한 Learned와 저속 wall-clock 출발의 판정은 각 원본으로 따로 관리한다.

새 Town04 Classical 운행에서 기록한 원본 pose·IMU·장면·힘으로도 4204를 별도로 재생했다. 실제 0.5m/s 정속 상태의 60개 Planner release 중 Learned 52개가 네이티브에서 승인됐다. 반환 궤적의 2초 전방 위치 평균은 0.384m였고 그때의 속도 평균은 0.004m/s였다. 정지 출발과 이미 움직이는 저속 구간을 모두 독립 평가에 포함해야 하는 근거다. 이 재생은 실제 Learned 권한이나 주행 범위에 합산하지 않는다.

Classical 후보는 새 네이티브 장면 승인 또는 기존 계획 교체 필요 시 현재 힘·pose를 읽어 계획한다. 실제 힘 샘플을 최대 5ms 간격으로 관측하고, 두 Planner 시도 사이에 최소 30ms를 둔다. 이미 승인된 계획을 봐서 같은 장면의 갱신이 권한을 10ms 이상 늘릴 수 있을 때만 다시 계산한다. 10ms 계산 기한 안에 검증을 마친 계획을 기다림 없이 제공한다. Learned 비교의 원래 50ms 입력 이력은 유지한다. 새 결과도 원래 센서·장면·힘·계획 만료 안에서 사용한다.

`aim13c5`의 장면 공급이 끊긴 프레임 452에서는 NX 모델 실행이 61.54ms였고 원래 노출부터 네이티브 장면 승인까지 116.55ms였다. 같은 10Hz 공급에서 기존 장면이 덮을 수 있는 새 영상의 계산 시간은 100ms다. `aim13c6`에서는 아직 원본 입력이 대기 중인 관측에서 계획 시도 간격을 소진하지 않도록 했다. 다음 최초 거부는 pose 인계 순서에서 발생했다. 계획이 사용한 실제 pose를 같은 로컬 소켓으로 먼저 송신한 뒤 계획을 제공하도록 수정했고, 송신하지 못한 pose에 의존하는 계획은 대기한다.

`aim13c7`에서 새 장면은 이전 명령 만료 7.20ms 전 확인됐고 새 계획은 4.27ms 전에 완성됐다. 다음 Controller release는 기존 명령 만료 4.44ms 뒤였고, Central Allocation은 만료 약 2.25ms 뒤 `RequestLost`를 기록했다. `aim13c8`의 70ms 취득 비교에서는 예정 857쌍 중 큐 포화로 42쌍이 누락됐고 노출에서 Host 소비까지의 p95는 238.52ms였다. 실시간 후보는 100ms 취득 설정을 사용한다. 70ms 시험의 소스, 설정 및 원본은 Host E에 보관했다.

## 검증 재현

기능 곡선 비교는 원래 `f02`와 `STRATADRIVE_M12_FUNCTIONAL_GNSS_HZ=20`을 사용한다. 빠른 Host 원장 장치를 지정할 때 `STRATADRIVE_M13_FUNCTIONAL_LEDGER_ROOT`에 기존 NVMe 디렉터리를 설정한다. Town04 60초 Classical은 `STRATADRIVE_M12_PLANNER=classical`, `STRATADRIVE_M13_CRUISE_REFERENCE=1`, `STRATADRIVE_M12_LIVE_CAN=1`, `STRATADRIVE_M12_LIVE_SOMEIP=1`, `STRATADRIVE_M12_STREAM_PLANT=1`, `STRATADRIVE_M12_HOST_EVIDENCE=1`을 함께 지정하고 `deploy/m12_2/run_distributed.sh`에 `endurance-1 11`을 전달한다. 속도·영상·권한·solver·정산은 기존 독립 감사에서 판정한다. [기존 기능 SIL 준비와 감사](m13-functional-sil.md)

실시간에서는 `deploy/m12_2r/profiles/prepare_operating.sh`의 소스로 Host와 NX를 준비한다. 양단에 `STRATADRIVE_M13_WALL_ACTIVE=classical` 또는 `learned`, `STRATADRIVE_M12_LIVE_PLANNER=1`, 50Hz Controller를 설정한다. Host의 영상 구성은 `nx_metric`과 `live_planner`를 사용한다. NX의 `deploy/m12_1b_transport.py receive`는 등록된 960×576 후보와 기존 모델 해시, 네이티브 Metric 실행물 및 `--live-planner`의 시험 디렉터리·Planner 실행물·Learned manifest·동일 route를 사용한다. Run 출력의 `nx/live-plan.jsonl`, `nx/central-1.events.csv`, `trial/shadow-transport.json`과 `trial/trace.jsonl`을 `python3 deploy/m12_2r/audit_active_plan.py "$RUN"`으로 대조한다. [운영 준비](m13-operating-runtime.md#검증-순서) · [Host 기록 준비](m13-host-audit.md)

기록은 Host E 볼륨에서 감사한다. 전체 wall-clock 여덟 회차의 NX 임시 기록 최대 점유는 회차별 14.36~15.21MB였으며, Town04 60초 기능 시험은 25.94MB였다. 호스트 원본 검증과 해당 시험의 NX 임시 저장 해제를 확인했다. Host Native 회귀의 물리 admission 36건은 모두 통과했다. 운영 생성 소스의 ARM64 38건은 기존과 동일하게 35건이 통과했다. 5ms 전용 기준의 합성 Actuator age가 31.49ms였고, 두 preview 시험에서는 기존 고정 소스와 마찬가지로 saved wait가 0건이었다. 세 실패의 기존 판정을 보존한다. [기존 비교 회귀](m13-host-audit.md#회귀와-검증-범위)

## 인수 판정

60초 저속 Classical 기능 SIL, 20Hz GNSS 취득·추정, 기능 처리량 개선 범위를 수용한다. wall-clock Active 후보는 실제 권한과 물리 적용의 연결까지 확인했다. 분산 실시간 Learned 물리 적용, 움직이는 상태에서의 실시간 fallback·고장 보호, 30초 반복 및 영상 Active 5·15·30분은 미수용이다. 5분 기능 AI Active와 15·30분 기능 반복도 남아 있다. 다음 실시간 검증은 실제 장면의 처리 꼬리 지연과 Controller 교체 경계가 연속 물리 권한을 제공하는지 함께 확인한다. M14 속도 확대의 인수 판정은 보류한다. [실측 요약](m13-active-runtime.json)
