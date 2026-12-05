# M12-2R 정상 분산 주행 검증

**R2 PASS · 동일 최종 빌드 8초 3/3 및 30초 정속 3/3 PASS · 전체 R3 FAIL.** 0.5m/s 직선 여섯 회차가 정상 정차와 종료까지 통과했다. 같은 빌드의 후속 곡선 회차는 frame 4772에서 보호로 전환됐다. 최종 실행 원본과 해시 목록은 `build/m12-normal-close/`에 있다.

GitHub 기준은 `fe74fa5591837644fda18568d399d145f88c1c71`이다. 시작 시 로컬 main에는 이 커밋의 후손 `f6d76fe2`와 `975de711`가 있었다. 전자는 최초 credit 일괄 획득 후 갱신을 나누어 발행하고, 후자는 마지막 물리 frame의 실제 actuator 취득과 WAL 정산을 확인한 뒤 End를 보낸다. 두 변경을 포함한 상태에서 시험했다.

## 최초 실패의 시간축

`m12final-short02/nx/rear-1-power.watch.csv`에서 slot 462는 원래 release보다 94.782µs 늦게 시작해 11.904µs 동안 실행됐다. 같은 행의 thread CPU 표본은 13.600µs다. 시작·종료와 CPU의 측정 경계에는 시계 호출 차이가 있다. slot 463과 464는 요청·시작·완료가 모두 0이다. 다음 실제 기록 465의 시작까지 완료 간격은 7.703ms였다. 463의 4ms 기한은 NX 46228054980430ns, 검출은 46228055273925ns였다. 앞서 NX 46228054553224ns의 proof 1278에서 service mask가 255에서 191로 바뀌었다. 같은 시간대 다른 여덟 owner의 행에는 실행이 있다.

rolling owner는 200µs I/O poll 사이에서 INIT 기준의 2ms release를 계산한다. 다음 release의 2ms 창이 남아 있으면 원래 wake 목표를 요청한다. 이미 지난 창은 비워 두고 독립 monitor가 원래 release + 4ms에서 검사한다. Power 실행 본체의 중앙값 / 최댓값은 기존 정상 운용 `drain-short01`에서 10.848 / 30.465µs, 재가입 포함 `m12final-short01`에서 9.952 / 33.665µs, 실패 회차에서 9.857 / 87.524µs였다. 463이 왜 실행되지 않았는지 당시 커널 스케줄링 이력은 없다. 462의 실행 시간이 짧았다는 정보로 그 이후의 I/O turn, IRQ, 선점 또는 wake 지연을 하나로 특정할 수 없다.

Power 재가입의 open 명령은 이미 epoch가 있는 상태에서 더 큰 epoch를 준비할 때 실행된다. 실패 당시에는 첫 epoch였다. 기존 정상 회차와 비교해 후속 스레드 표본에서 재현 가능한 간섭 경로를 확인했다. `rt3-short01/nx/thread-scheduling.csv`에서 FIFO17 Power owner와 SCHED_OTHER 기록 스레드 네 개가 CPU 6에 배치됐다. 새 CARLA fixture에서는 스레드를 생성하기 전에 기존 보조 I/O CPU로 이동한다. PID와 배치 기록 이후의 운용 owner는 원래 CPU와 FIFO 우선순위를 사용하고, 독립 monitor는 CPU 0의 FIFO20을 사용한다. watchdog의 고정 길이 행은 시작 전에 할당한 ring에 기록한다.

`drain-long02`의 engine spool과 양단 wire를 `inspect_interrupted_release.py`로 다시 읽었다. frame 3523이 마지막 정상, 3524가 첫 보호였다. epoch 1, Rear grant token 13030에서 Central SDK 등록부터 send-begin까지 1.311605ms, grant의 원래 source부터 결과 수신까지 3.966370ms였다. 이 회차에서 대조한 2,947개 grant의 각 최대값이다. 각 p50은 0.031393ms, 0.998472ms였다. 같은 sender에서 7개 credit이 발행됐다. 송신기 선점 주체는 미상이다.

| 원본 proof | 도착 시 다음 구간 여유 | 세 Actual |
|---|---:|---|
| 49440 | +0.703541ms | 세 취득 모두 새 command 생성 전 |
| 49441 | +0.172115ms | Brake 취득이 이전 command에 해당 |
| 49442 | −0.439317ms | 세 취득 모두 인과관계 충족 |

Central은 실제 Receiver가 선택한 epoch·sequence·source에 일치하는 원래 수신 envelope를 선택한다. 최근 32개 전달 위치의 Actual metadata와 envelope를 ingress에서 한 번 저장해, 매 proof turn에 같은 원본을 반복 decode/encode하는 비용을 줄였다. 정상 갱신에서는 보호 요청과 실제 grant·command를 큐에 넣은 뒤 해당 turn의 credit을 송신한다. 최초 credit 획득, 각 lane의 FIFO, grant 응답 대기, Leaf 취득 시각 및 Host admission 식은 그대로 사용한다. UE는 solver·ingress 고정 길이 기록과 타이어 관측 배열을 미리 할당하고 terminal export와 actor close 이후 전용 writer를 해제한다.

Central의 allocator는 이전 명령의 결과가 정산되고 실제 새 Rear grant가 도착해야 새 allocation을 발행한다. Leaf의 관측은 실제 실행 turn에 취득되므로 새 명령이 도착해도 세 actuator가 같은 proof에서 즉시 인과조건을 만족하지 않을 수 있다. Host는 실제 ingress와 적용 시점 모두에서 원본 기한을 다시 검사한다. 이번 변경은 이 순서와 Leaf 주기, 동작 위상을 유지한다.

## 첫 번째 후보의 Host CARLA 및 Orin NX 결과

실행 소스는 `0baa85844a2e691f31509a5ac5aa95fc58e89776`이다. `build/m12-normal-runtime`에 해시 목록, 회차별 원본과 판정이 있다. 짧은 세 회차는 각각 새 CARLA session에서 800개 물리 구간을 실행하고 모두 정상 종료했다. Power의 최대 wake 지연은 각각 94.509, 150.914, 71.910µs였으며 1ms 이상 건너간 wake는 없었다.

| 회차 | 연속 목표 대역 (s) | 대역 MAE (m/s) | 선택 시 여유 하한 최소 / 중앙 (ms) | Host Plant · UE · NX |
|---|---:|---:|---:|---|
| m12norm1-short01 | 0.6600 | 0.02700 | 1.282 / 2.129 | 0 · 0 · 0 |
| m12norm1-short02 | 0.6600 | 0.02701 | 1.244 / 2.056 | 0 · 0 · 0 |
| m12norm1-short03 | 0.6599 | 0.02703 | 0.781 / 1.925 | 0 · 0 · 0 |
| m12norm1-long01 | 7.9100 | 0.01833 | 0.916 / 1.264 | 1 · 0 · 1 |

첫 장시간 시험에서 frame 2451까지 정상 권한을 사용했고 2452부터 Host가 보호를 선택했다. NX Plant에 실제 도착한 마지막 Actual은 sequence 21370이었다. 직전 네 개의 calibration age는 996.604, 997.604, 998.602, 999.605ms였다. 마지막 age는 1,000.604573ms였고 같은 패킷의 투영 센서 age는 약 0.443ms였다. frame과 센서 시각의 순서는 유지됐다. NX Plant가 1초 유효기간 검사에서 종료한 뒤 Host가 peer close를 검출했다. Drive의 HV fault는 Host 보호보다 13.184–15.597ms 늦었다. 이 회차는 정상 정지에 실패했고, 보호 상태를 포함한 4,900개 물리·solver·EV/WAL과 drain은 완료됐다.

Host와 NX는 시작 시 실측한 8개 왕복 구간의 교집합으로 투영 범위를 고정한다. 재확인 왕복의 양 끝이 이 범위 안에 들어와야 고정 범위의 확인 시각을 갱신할 수 있다. 당시 19번째 초에 재확인 왕복 813개가 발생했고 20번째 초의 모든 왕복 하한은 최초 허용 하한보다 적어도 39µs 낮았다. 별도 일반 권한 SSH를 이용한 120초 단조 시계 표본에서는 첫 10초와 마지막 10초의 상·하한 중간값이 약 3.917ms 이동했다. 두 시계의 상대 이동과 전송 지연은 독립적인 요인이며 장치별 원인은 특정하지 않았다. 기존 성공 `drain-long01`에서는 같은 방법으로 마지막 초에도 고정 하한 위에 0.725ms가 남았다.

Host의 실패한 시계 요청은 마지막 성공 시각을 전진시키지 않는다. 기존 코드는 실패 응답을 받을 때마다 즉시 다음 요청을 발행했다. 두 번째 후보에서는 마지막 요청 시각과 응답 대기 상태를 구분하여 재시도 간 최소 간격을 10ms로 두었다. 성공의 500ms 후 재확인, 원래 ±1ms startup padding, 구간 포함 여부, 1초 만료, 센서 stamp 및 원본 증거는 유지한다.

## 두 번째 후보와 UE 종료

`8ac64b50619974009a21af2b901cd32a85613235`의 `m12norm2-short01–03` 모두 정속 대역 약 0.660초, 정상 감속·정차·HV-off·Complete, EndAck와 800개 WAL 정산을 기록했다. 원본 대조, 물리 skip, 만료 적용, 예상 밖 보호, 세 queue overflow, 9개 owner 및 monitor 기한 검사에 이상이 없었다. 선택 여유 최소값은 1.115 / 1.028 / 1.099ms, 대역 MAE는 0.02700 / 0.02703 / 0.02700m/s였다. Power의 최대 wake 지연은 106.670 / 404.240 / 92.462µs, 1ms 이상 wake 간격 초과는 0회였다.

셋째 회차에서 NX와 Host Plant는 0이었고, CARLA는 완료된 세션을 닫은 뒤 `FEngineLoop::AppPreExit → StaticExit → UEdGraphNode::BeginDestroy`에서 −11을 반환했다. 실행 중인 엔진의 해당 명령은 graph pin의 플래그를 읽었고 주소 0x29에서 실패했다. 원래 포인터를 손상시킨 코드 위치를 가리키는 이력은 없다. 첫째와 둘째 회차의 UE는 0이었다. 8초 인수는 2/3, 이 빌드의 30초 시험은 0회다. 원본은 `build/m12-normal-final/raw/`에 있다. 후속 후보에서는 닫힌 세션의 클라이언트가 마지막 응답을 받고 실제 종료한 뒤, game instance가 살아 있는 game thread에서 CARLA의 기존 RPC 및 secondary worker 종료를 먼저 호출한다. 그 후 UE의 일반 엔진 종료와 최종 GC가 진행된다.

## 세 번째 후보

검증 소스는 `ee5cc8fb3bce9225529601984bc04055702b374c`다. Host Plant SHA-256은 `86ec46e6b8dbbff999e6c396e7f9c02fe9450ec61ce2cd0b8218ac66f92501b8`, NX adapter는 `31c15f1d1456a372f5ec04e0d52122d799266a56c6d83e9a9bbad1c0336bb38a`, UE CARLA module은 `16a7c35d416c8f108a1e1e4023a7e095b47ad0d1615ee3a66b49b9b6c15e7ed4`이다. PhysXVehicles는 `f036d6c03ac51347d076e64dc827787f693685da5451cd552cde536227a6b3ce`다. Host game thread FIFO 10, SSH 전달 FIFO 8, 기존 NX 프로세스 배치와 streaming profile을 사용했다. 회차 사이에 실행물과 launcher를 수정하지 않았다.

| 회차 | 정상 / 정차 구간 | 연속 목표 대역 (s) | 대역 MAE (m/s) | 선택 여유 최소 / p50 (ms) | Power 최대 wake 지연 (µs) | UE / Plant / NX |
|---|---:|---:|---:|---:|---:|---|
| m12norm3-short01 | 476 / 242 | 0.6600 | 0.02709 | 1.038 / 1.956 | 99.607 | 0 / 0 / 0 |
| m12norm3-short02 | 476 / 240 | 0.6600 | 0.02708 | 1.115 / 2.019 | 127.523 | 0 / 0 / 0 |
| m12norm3-short03 | 476 / 242 | 0.6600 | 0.02699 | 1.387 / 2.107 | 415.815 | 0 / 0 / 0 |
| m12norm3-long01 | 4,277 / 540 | 30.320020 | 0.005788 | 0.994 / 2.021 | 68.526 | 0 / 0 / 0 |
| m12norm3-long02 | 4,277 / 542 | 30.319992 | 0.005796 | 0.816 / 1.885 | 313.769 | 0 / 0 / 0 |
| m12norm3-long03 | 4,277 / 542 | 30.320001 | 0.005788 | 0.195 / 1.903 | 441.799 | 0 / 0 / 0 |

단기·장시간 각각 독립 run UUID 3개와 같은 실행 해시를 확인했다. 8초 회차마다 800개씩 물리·solver·EV 원본 일치 및 WAL drain, skip·만료 적용·보호·overflow 0, 9개 owner와 독립 monitor의 실제 실행 및 4ms 기한을 확인했다. 정상 감속 후 단기 각 회차 마지막 bus 전압은 약 0.0030 / 0.0033 / 0.0030V, 마지막 압력은 모두 100,000Pa였다. 물리 active ratio는 각각 1.00042 / 1.00046 / 1.00040이었다. tick 간 wall 시간의 최댓값은 11.523 / 11.484 / 11.574ms였다. 각 회차의 10ms 물리 격자에서 빠진 release는 없었다.

기존 `drain-short01–03`의 선택 여유 최소 / p50은 1.504 / 2.066, 1.046 / 2.138, 0.948 / 2.204ms였다. 기존 성공 장시간 `drain-long01`은 1.049 / 2.088ms와 대역 30.320초, MAE 0.005788m/s를 기록했다. 선택 여유는 실제 stage 시각이 clamp된 경우의 보수적 하한이다. 기존 실패 proof 세 개는 Host 수신 시점에서 여유를 계산했다. 새 단기 각 795개 Rear Power 거래에서 SDK queue p99는 0.103 / 0.086 / 0.078ms, 결과 왕복 p99는 1.397 / 1.404 / 1.200ms였다. 기준 실패 회차의 모든 대응 거래에서 각각 0.366 / 1.581ms였다. 표본 길이와 부하가 다르고 선택 여유가 회차마다 증가하지는 않았다.

장시간 세 회차에서 Host 보호, 4ms 위반과 누락, 격자 skip, 만료 적용, queue overflow는 모두 0이었다. 각 회차의 4,900개 receipt·solver·EV/WAL 정산과 terminal EndAck가 일치했다. 최종 물리 정차 압력은 모두 100,000Pa, 최종 bus 전압은 모두 0.000001V 미만이었다. 세 회차의 물리 active ratio는 1.000065 / 1.000067 / 1.000074, tick 간격 p99는 11.844 / 11.883 / 11.633ms였다. Power 실행 본체 최대 시간은 27.745 / 212.360 / 74.594µs였고, 원래 wake 목표 대비 1ms 이상 지연은 0회였다. 30.320초는 전체 49초 물리 구간 중 목표 대역의 연속 길이다.

장시간 SDK queue 최대는 0.341 / 1.002 / 0.251ms, 원본 grant에서 Central 결과까지의 최대는 2.014 / 2.804 / 1.816ms였다. 원본 실패 회차의 1.312 / 3.966ms와 같은 산식이다. 모집단은 Rear로 전송된 operation 2의 모든 완결된 거래이며 각 4,895 / 4,894 / 4,895건이다. `measure-grants.py`는 `central-1.transport.csv`의 epoch·token을 `central-1.sdk-api.csv`의 owner_epoch·owner_token과 연결한다. SDK 대기는 send-begin − tx-queued, 결과 시간은 central-result-received − 요청 original_source다. 최종 장시간 시험의 선택 여유 최저 0.195093ms는 기존 성공 장시간 시험보다 작았다.

`timing_contract.py`로 단기 첫 회차의 세 actuator·원본 grant·Host proof를 재조립했다. 실제 선택된 476개 proof의 Host 수신부터 물리 적용까지 p50 / p99 / 최대는 0.402 / 0.829 / 0.874ms였다. 각 proof의 실제 stage 시각은 수신과 적용 사이에 있으며 보수적 상·하한은 `timing-short01/m12norm3-short01/proof.csv`에 있다. 장시간 세 회차의 시계 로그에는 각각 106개 왕복이 있고 startup 이후 거절은 없었다. 그러므로 동일 빌드 반복을 확인했으나 앞선 시계 드리프트를 재현한 상태의 장기 가용성을 입증한 것은 아니다.

## 후속 곡선 시험과 R3 잔여 조건

직선 6회가 통과한 뒤 같은 실행물로 `m12norm3-curve01`을 실행했다. 기존 M8 Town04_Opt 곡선 sector 160과 PurePursuit, 목표 0.5m/s를 사용했다. 경로 SHA-256은 `d21f0bf96b7572373995e95bb8ad6bd2f2902c2d63a75ee6ce1a073f93e1ee1c`다. 실제 NX 제어 입력의 pose·source와 경로 일치, 20Hz 횡오차 p95 0.00520m, 방향 오차 p95 0.1274°, 진행 19.966m를 확인했다. 정상 구간 목표 대역은 연속 28.830초였다. 후륜 최고 0.58775m/s로 기존 곡선 과속 기준 10%를 넘어 17.55%였다.

frame 4771이 마지막 정상 구간이고 4772가 첫 보호 구간이었다. 시계 재확인은 유효했고 보호 전 9개 owner의 watchdog fault는 없었다. 스풀·양쪽 wire·Host ingress와 원래 2ms reserve를 다시 대조한 결과는 다음과 같다.

| proof | Host 수신 시 여유 | 원본 및 시간축 |
|---|---:|---|
| 68693 | +2.767326ms | 세 Actual 인과조건 충족, mask 255. Host 도착 약 12µs 후 UE가 변경된 Actual을 수신·수용 |
| 68694 | +2.165555ms | 세 Actual 인과조건 충족. 실제 release 이후 command span과 proof freshness가 함께 남는 시간이 약 0.980ms |
| 68695 | −0.369441ms | 다음 wire 도착은 68694보다 약 2.535ms 뒤. 원래 command/root의 다음 구간 여유 소진 |

UE의 수신 수용은 다음 물리 frame을 적용하기 위한 stage와 구별된다. 기존 물리 위상에서 frame 4772의 release는 Host 957952599933861ns였다. 68693의 시각 조건만 보면 release 뒤 약 0.381ms가 남지만, wire에는 이미 후속 68694가 도착해 있었다. 68694의 실제 UE 처리 순간은 변경 ingress 기록에서 확인되지 않는다. release 재구성 결과는 `complete_on_wire_without_normal_application`이다. 실제로 다음 정상 명령이 stage됐다는 기록은 없다. Host 선택 시각은 957952605145233ns이며 이전 적용 명령 만료보다 약 0.960ms 늦었다. Drive HV fault는 보호 선택보다 16.424–18.836ms 뒤였다. 회차의 원본으로는 그 짧은 창에서 UE가 실행된 시각이나 선점한 스레드를 특정할 수 없다. 과거 frame 3524의 첫 인과적 proof가 늦었던 사례와 이번에 UE가 이미 인과적 proof를 받아 둔 사례는 최초 관측이 다르다.

곡선도 4,900개 물리·solver·EV/WAL, drain, skip 0을 기록했다. 보호 뒤 NX가 종료되어 마지막 frame까지의 NX pose 및 감시 coverage가 끊겼고, 정상 정차·Complete·EndAck는 실패했다. UE 0, Host Plant 1, NX 1이었다. `curve01-interruption.json`과 `curve01-route-audit.json`에 양쪽 판정이 있다.

**R2 PASS, 동일 최종 빌드의 0.5m/s 직선 8초·30초 반복 PASS, 전체 R3 FAIL**이다. 다음 R3 판정에는 곡선에서 원래 유효 창 안의 stage·물리 적용, 과속 10% 이내, 정상 감속·HV-off·Complete·종료가 필요하다. 기존 계획의 2m/s와 5분 지속 운용은 미검증이다.

## 회귀와 보존

최종 시험 소스에서 native 1,711/1,711, wire 4/4, WAL 6/6이었다. native에는 기존 command 및 wall admission 회귀를 포함한다. 분리 실행한 M4는 15/16이고 기존 `M4AsyncRuntime.TransportTraceCorrelatesOriginalAuthorityWithoutChangingPhysicalResponse` 한 건만 실패했다. `regression/assets.json`에서 봉인된 모델·설정 해시와 planner revision 4204를 확인했다. 기존 Reference SIL 자료, LFS 정책·대상 35개, 사용자 수정 두 파일의 SHA-256을 보존했다. 이 작업에서 수행한 실장 시험은 정상 운전과 정상 종료 경로다.

## 저장과 재현

시험에서 사용한 frozen directory에는 `source.commit`, `runtime.env`, `host.sha256`, `nx.sha256`, 실행한 Host binary와 CARLA module manifest가 있다. 시험 전마다 Host raw·전용 WAL·NX 여유 바이트와 실행 해시를 확인했다. 기존 raw와 동일한 디렉터리 구조를 사용하고, SQLite는 Host NVMe의 회차별 WAL 경로에 둔다. 각 시험의 UE module 설치·복원 결과도 저장한다. 최초 기준 `build/m12-stable/raw`와 원본 WAL을 보존했다. 저장 공간을 회복하기 위해 이전 ASan 시험의 고아 로그 writer를 종료한 후 닫힌 로그 12,738,695,168바이트를 `/e/stratadrive-m12-fe74fa55/retained-runs/rt-asan-normal01/runtime/server.log`에 옮겼다. 전체 바이트 대조 후 기존 경로에서 같은 파일을 가리킨다.

원본 증거를 다시 판정하는 명령은 저장소 루트에서 실행한다. 최종 직선 시험의 경로는 다음과 같다.

```bash
series="$PWD/build/m12-normal-close"
id=m12norm3
python3 deploy/m12_2r/inspect_interrupted_release.py build/m12-stable/raw/drain-long02
python3 deploy/m12_2r/inspect_interrupted_release.py "$series/raw/$id-curve01"
python3 deploy/m12_2r/audit_repeats.py "$series/raw/$id-short01" "$series/raw/$id-short02" "$series/raw/$id-short03" --ticks 800 --plateau-ms 500
python3 deploy/m12_2r/audit_repeats.py "$series/raw/$id-long01" "$series/raw/$id-long02" "$series/raw/$id-long03" --ticks 4900 --plateau-ms 30000
python3 deploy/m12_2r/endurance_metrics.py "$series/raw/$id-long03"
python3 deploy/m12_2r/timing_contract.py /tmp/m12-timing-NEW "$series/raw/$id-short01"
```

동일 장비에서 새 주행을 다시 수행할 때는 시험 소스 커밋의 checkout을 사용한다. Host `build/m12-2-host/local.env`와 봉인된 Host·UE·NX artifact가 필요하다. 기록 디렉터리를 재사용하면 launcher가 중단된다. 새 디렉터리에 원래 binary와 manifest를 복사하고 새 접두사를 부여한다. 아래 명령의 `repo`는 원래 checkout이며, `work`는 새 경로다. 기존 checkout의 사용자 수정을 보존한다.

```bash
repo=$PWD
frozen=$(realpath "$series")
work=/e/stratadrive-m12-fe74fa55/repro-NEW
git worktree add --no-checkout --detach "$work" "$(cat "$frozen/source.commit")"
git -C "$work" restore --source=HEAD --worktree -- deploy profiles tests/integration/carla tools/carla
cd "$work"
mkdir -p build
ln -s "$repo/build/m12-2-host" build/m12-2-host
fresh="$repo/build/m12-normal-repro-NEW"
mkdir "$fresh" && mkdir "$fresh/raw"
cp "$frozen"/{source.commit,nx.sha256,m12_remote_wall_plant} "$fresh/"
ln -s "$(realpath "$frozen/module")" "$fresh/module"
sed 's/^SERIES_ID=.*/SERIES_ID=m12reproNEW/' "$frozen/runtime.env" > "$fresh/runtime.env"
python3 - "$repo" "$work" "$frozen" "$fresh" <<'PY'
import hashlib, sys
from pathlib import Path
repo, work, old, new = map(Path, sys.argv[1:])
lines = []
for record in (old / 'host.sha256').read_text().splitlines():
    digest, name = record.split('  ', 1)
    path = Path(name)
    if path.is_absolute():
        name = str(work / path.relative_to(repo))
    elif name == 'runtime.env':
        digest = hashlib.sha256((new / name).read_bytes()).hexdigest()
    lines.append(f'{digest}  {name}')
(new / 'host.sha256').write_text('\n'.join(lines) + '\n')
PY
bash deploy/m12_2r/run_normal_repeats.sh "$fresh"
```

실제 launcher는 short에서 800 tick·500ms 정속 요청, long에서 4,900 tick·30,000ms 정속 요청을 사용한다. 목표는 0.5m/s, 대역은 ±0.05m/s다. 회차마다 기존 `run_integrated.sh`와 NX의 `run_ecus.sh`를 호출한다. 같은 profile의 세 회차는 독립 세션, 동일 실행물 및 설정이어야 한다. 첫 실패에서 중단하고 원본을 보존한다.

후속 곡선 제어 및 장시간 정상 운용의 실제 회차별 판정은 [M12-2R 곡선 제어와 장시간 정상 운용](m12-curve-endurance.md)에 기록했다.
