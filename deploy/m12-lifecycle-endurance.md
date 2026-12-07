# M12-2R CARLA 수명주기와 정상 지속 운용

이 문서는 12월 5일 후보의 기록이다. 12월 7일 최종 실행물의 판정은 [v3 인수 보고서](m12-v3-acceptance.md)에 있다.

운용 기준 소스는 `bbf09cc50647cd373677159957ae9430e6556b9b`이고, 보고의 시작점은 main `2b814b34c6e418ecdf94a31a2c1f186db68bb50a`다. 동일 차량 빌드의 개발 시험에는 50ms bounded clock, ±1,200ppm 진행률 가정, 원래 source·dependency·expiry·Host cap, SpeedPI 1.4/0.08, Pure Pursuit 및 기존 10ms 물리·320 solver bin·1ms 적분·2ms ECU·4ms watchdog·30ms HV·2ms reserve를 사용했다. R2는 PASS이고 R3는 FAIL이다.

## Track A. UE 종료

`m12k3-short01`의 probe·Host Plant·NX는 각각 0을 반환했고, 800개 receipt, 정차·HV-off·Complete·EV/WAL·EndAck 이후 UE가 −11을 반환했다. `runtime/server.log`의 Game Thread 스택은 `AppPreExit → StaticExit → IncrementalPurgeGarbage → UObject::ConditionalBeginDestroy → UEdGraphNode::BeginDestroy`이며 실패 주소는 `0x29`다. 고정 clock의 `m12norm2-short03`에서도 같은 호출 위치와 주소가 기록돼 있다. 보존 로그의 명령 주소는 현재 엔진의 `BeginDestroy+0x47`와 맞는다. 역어셈블 결과는 `Pins[I]`를 읽은 다음 `testb $0x8,0x26(%rdi)`로 flags를 검사한다. 주소가 `0x29`이므로 이 명령에서는 유효하지 않은 pin 값 `0x3`을 가리킨다. 이 결과로 실패 지점을 좁혔으며 원래 객체, 핀 배열의 기원과 최초 손상 시각은 미확정이다.

`build/m12-stable/fifo-short02-core.txt`에는 Python 종료 경로가, `build/m12-stable/forward-short02-core.txt`에는 스케줄 변경 후보의 `GLargeThreadPool->Destroy → FSafeRecyclableEvent::Trigger`가 남아 있다. Python 비활성 빌드에서도 후자의 스택이 발생했다. 이전 `renew-short01`은 GC 참조 열거 중에 실패했다. 각 스택의 crash site와 그 전에 실행한 조건을 개별적으로 보존했다.

종료 요청 전에 recorder worker의 append queue를 끝까지 drain 및 join하고 spool과 receipt·pending 상태를 해제한다. 기존 close RPC가 actor를 제거하고 세션·mapping을 닫은 뒤 probe가 종료한다. supervisor가 해당 run UUID와 probe 0을 확인하고 game-thread 스케줄을 복귀시킨다. Game Thread가 같은 UUID를 읽으면 살아 있는 game instance로 RPC와 secondary server를 정지한 뒤 `RequestEngineExit`를 호출한다. short01은 그 이후의 최종 GC에서 실패했다. 병렬 GC는 해당 종료 경로에서 비활성이다.

기존 overlay는 movement unity 전체를 같은 movement 헤더로 다시 컴파일하고, 원본 링크 입력의 SHA-256과 엔진용 response를 검사한다. 추가 movement 메서드는 nonvirtual이며 헤더에서 반사 필드와 객체 데이터 멤버가 같다. 이 확인은 source 및 linkage 수준이다. 엔진, 외부 CARLA의 수정된 소스, 생성된 UE header, 타입·할당자 수명주기의 완전한 일치는 추가 디버그가 필요하다. ASan보다 먼저 고정 바이너리의 가벼운 진단과 보존 스택을 사용했다.

원본 module과 overlay의 최소 Town03/Town04 비교에 동일 UE·NullRHI·PythonScriptPlugin 비활성 옵션과 엔진 자체 15초 종료를 사용했다. 원본 두 지도, overlay Town04와 overlay Town03의 actor 시험은 실제 0으로 종료했다. Overlay의 `overlay-world03-02`에서는 차량 actor나 NX 없이 map을 읽고 client가 0으로 종료한 뒤, `LogExit: Exiting.` 다음에 `Pure virtual function called!` 및 `Signal 6 caught.`가 기록됐다. 실제 process 반환값은 −11이었다. 이 로그에는 short01의 `BeginDestroy` 호출 스택과 주소가 없다.

최초 원본 actor 회차에서 destroy RPC 직후 actor 목록이 남아 client 검사가 실패했다. 후속 probe는 destroy RPC 성공과 후속 world snapshot에서 actor 제거를 각각 확인한다. 최초 NoDrive solver 회차는 `m7_1q_probe.py`의 route 없는 경로에서 `native_route` 초기화가 누락되어 solver를 시작하기 전에 실패했다. route 경로 변수 초기화를 수정했고 기존 실패 원본을 보존했다.

## Track B. 동일 빌드의 개발 시험

`long22/23/24`는 각각 독립된 UE와 NX 세션으로 4,900개 물리·정산을 완료했다. `long21`는 재현 checkout에서 CARLA Python 경로가 빠져 월드 준비에서 중단됐다. 재현 준비 스크립트가 기존 환경 파일의 네 build 경로와 Python import를 시작 전에 확인하도록 했다.

| 회차 | 속도 대역 / MAE | 최대 과속 | 실제 물리 sim/wall | Tick p50 / p95 / p99 / max (ms) | 선택 여유 min / p1 / p5 / p50 (ms) | 적용 시계 폭 p50 / p95 / max (ms) | 재확인 |
|---|---|---:|---:|---|---|---|---:|
| long22 | 30.180001s / 0.015535m/s | 4.929% | 1.000054 | 10.000 / 11.700 / 11.849 / 12.104 | 2.400 / 2.462 / 2.544 / 3.027 | 0.468 / 0.648 / 0.823 | 969/969 |
| long23 | 30.180026s / 0.015495m/s | 4.926% | 1.000017 | 10.000 / 11.492 / 11.635 / 11.959 | 0.597 / 2.042 / 2.115 / 3.115 | 0.510 / 0.664 / 0.885 | 967/967 |
| long24 | 30.169996s / 0.015498m/s | 4.931% | 1.000055 | 10.000 / 11.217 / 11.395 / 11.602 | 1.586 / 2.030 / 2.113 / 3.056 | 0.531 / 0.695 / 0.824 | 967/967 |

세 회차 모두 clock freshness 만료, watchdog 누락 및 4ms 위반, 만료 명령 적용, 물리 skip, queue overflow, 예상 밖 보호 0건이다. 실제 선택된 모든 원래 NX proof와 WAL·solver 기록을 대조했다. 이전 후보의 frame 2474에서 proof 33394는 재확인 40/40 상태에서 12ms prospective 여유 −0.665ms였고 새 parent proof는 보호 뒤에 도착했다. 50ms 후보의 동일 속도 직선 세 번에서는 최저 선택 여유가 각각 양수였고 30초 대역을 채웠다. 300초 회차에서 여유 소진이 다시 관측됐다.

`curve21/22`는 Town04_Opt sector 160에서 연속 목표 속도 대역 30.18/30.17초, 곡률 대역 각 30.2초, 횡오차 p95 0.0030/0.0030m, 방향오차 p95 0.092/0.090°, 최대 과속 4.93/4.93%를 기록했다. 두 회차의 원래 NX pose 계보, 4,900개 physical/EV/WAL 및 EndAck, UE 종료 0을 확인했다. `curve23`은 30.18초 대역, 4,900개 정산, EndAck와 UE 0이었다. NX fixture는 1이었다. Plant가 End를 받은 0.377ms 뒤에 정기 release가 하나 더 예정됐고 해당 release에 owner 시작과 완료가 비어 있었다. watchdog은 NX End 수신 4.386ms 뒤, Host EndAck 이후 보수 범위 4.008–4.394ms에 그 슬롯을 검출했다. 이 회차의 기존 인수는 FAIL이다.

NX Plant의 종단 후보에서는 실제 EndAck 송신 완료를 마지막 guard job에 포함하고 다음 정기 release 전에 monitor를 quiesce한다. 종단 flush가 실패하거나 watchdog이 실제 실패를 기록하면 감사 파일을 보존하고 NX 실패를 반환한다. 2ms release와 4ms deadline 계약을 적용한다.

`straight131`은 1.0m/s 직선의 30.180초 속도 대역을 기록했고 정상 정차 proof가 적용된 뒤 frame 4028에서 Host 보호로 전환됐다. NX Central은 NormalStop 시작 2,500.259ms 뒤 `normal stop completion missing`으로 종료 경로에 들어갔다. Host brake는 이보다 0.718–1.064ms 뒤였다. Steering·BMS의 빈 watchdog 슬롯은 각각 NormalStop 시작 후 2,604.704/2,768.903ms에 있었으므로 관측된 순서상 Central의 완료 실패 뒤다. 차량은 Complete·EndAck 감사를 통과하지 못했다. 엔진과 CARLA probe는 0, NX fixture는 1이었다.

`endurance31`은 32,200 tick을 요청했다. Frame 6554에서 마지막 정상 명령이 적용됐고 frame 6555에서 Host 보호가 물리에 적용됐다. 그때까지 clock은 1,199/1,199를 재확인했고 마지막 갱신 후 17.929ms가 지났다. 이전 선택의 Host expiry는 보호 선택 0.341ms 전에 끝났다. 양쪽 wire에서 일치한 proof 102812는 Host 수신 때 0.010ms의 prospective 여유가 있었고, 0.646ms 뒤의 실제 UE ingress에서는 −0.637ms였다. 이 ingress는 원래 proof의 수신 확인이며 물리 선택 기록과 별개다. 보호의 Host 시각을 NX 범위로 변환하면 이후 Drive fault까지 11.572–12.203ms다. NX Plant는 sensor frame 6,143개를 기록하고 End 없이 종료했다. 56.970초 대역과 보호 tail을 포함한 32,200/32,200 Host 물리·EV/WAL, 물리 skip 0, UE/probe 0, Host Plant/NX 1을 기록했다. 300초 정상 주행과 NX EndAck 인수는 FAIL이다.

실제로 선택된 6,002개 정상 명령의 여유 min/p1/p5/p50은 1.492/2.206/2.303/2.719ms, 적용 시계 폭 p50/p95/max는 0.551/0.730/0.883ms였다. 이 분포는 보호로 전환하기 전에 수용된 명령만 집계한다. 세 NX adapter의 overflow는 0이고 RX·authority·SDK evidence high-water의 최대는 각각 4/4/71이다. 보호 tail과 export를 포함한 UE RSS는 첫 표본 3.243GB, 끝 3.198GB, 최대 3.261GB였다. Host Plant RSS는 10.9→12.7MB, CPU 평균 7.45%였다. NX Central RSS는 9.18MB였고 CPU 평균 45.55%였다. NX 표본은 연결 종료 시점까지이며 322초 전체 물리 구간에서 NX가 활성인 상태의 자원 측정은 미확정이다.

300초 시험 직전 Host 증거 볼륨, 활성 spool, NVMe WAL, NX에 각각 39.073/3.287/3.250/49.355GB가 비어 있었다. 기준 49초 회차의 322초 외삽은 약 13.2GB이며 실제 실패 회차의 보호 tail은 정상 원본보다 기록량이 적다. 실운용 중 원본 아카이브 복사와 전체 회귀를 시작하지 않았다. 종료 후 WAL과 engine spool은 시험마다 원본과 복사본의 파일별 SHA-256을 대조한 뒤 보존 경로로 연결했다.

## 판정

| # | 항목 | 상태 | 확인 사항 |
|---:|---|---|---|
| 1 | 기존 SIGSEGV 원인 분석 | OPEN | `Pins[I]`의 유효하지 않은 값으로 범위를 좁힘. 손상 기원 미확정 |
| 2 | 최소 재현 | OPEN | 독립 lifecycle 비교에서 동일 장애 재현 여부 확인 중 |
| 3 | 원본 CARLA와 수정 모듈 비교 | OPEN | 같은 headless 실행 조건에서 startup·world·actor 비교 |
| 4 | 객체·worker 수명주기 분석 | OPEN | 세션 close·worker join 경로 확인. graph pin 수명 추적 필요 |
| 5 | 개선 후 최소 lifecycle 20회 | BLOCKED | UE 원인 및 수정 후보 미확정 |
| 6 | 전체 Runtime의 실제 UE 종료 | FAIL | `short01` −11. 나머지 회차의 실제 반환값 개별 보존 |
| 7 | 50ms clock의 30초 실제 운용 | PASS | 동결 차량 런타임에서 세 회차 clock 및 원래 deadline 대조 |
| 8 | 30초 직선 기능·타이밍 반복 | PASS | 독립 동일 실행물 3/3 |
| 9 | 0.5m/s 곡선 기능·타이밍 반복 | FAIL | 초기 동일 빌드 2/3. 세 번째는 NX Plant 종단 watchdog |
| 10 | 1m/s 및 2m/s 실제 운용 | FAIL | 1m/s 직선의 NormalStop 완료 실패 |
| 11 | 300초 실제 정상 주행 | FAIL | 56.970초 정상 속도 대역 뒤 보호 및 NX EndAck 미완료 |
| 12 | 장시간 명령 여유와 시계 | FAIL | 보호 직전 1,199/1,199 재확인, proof 102812의 UE ingress 여유 −0.637ms |
| 13 | 동일 최종 빌드 8초 3/3 | BLOCKED | 통합 수정 빌드 미확정. 기준 실행물 2/3 |
| 14 | 동일 최종 빌드 30초 3/3 | BLOCKED | 통합 수정 빌드 미확정. 기준 실행물 3/3 |
| 15 | 곡선·지속 최종 인수 | BLOCKED | 통합 수정 빌드 및 정상 300초 근거 필요 |
| 16 | 기존 기능과 안전 회귀 | PASS | 보존 Host 바이너리 native 1,711/1,711, wire 4/4, WAL 6/6, M4 기존 15/16 재현 |
| 17 | R3 종료 | FAIL | 종료, 곡선·속도·지속 인수 조건이 남음 |
| 18 | M12-2R 잔여 | OPEN | graph pin 기원, 장기 명령 공급, 속도별 NormalStop 및 동일 빌드 인수 |

자산 검사에서 D-FINE 및 GRU의 기준 SHA-256이 일치했다. Git LFS 35개 및 사용자 수정 두 파일의 기준 목록·해시도 일치했다. 기존 M11, Reference SIL, M12-2B, R2 및 R4 원본과 판정은 이전 근거에서 확인할 수 있다. [R3 안정화 및 R4 기록](m12-r3-stabilization.md) · [Clock qualification](m12-clock-stabilization.md)

## 원본과 실행물

- Host 기준 원본 `/e/stratadrive-m12-clock-80b00dec/candidate3/raw`, `/e/stratadrive-m12-6175f3e6/candidate3/raw`, `/d/shin/StrataDrive/build/m12-stable/raw`
- 개발 증거 `/e/stratadrive-m12-lifecycle-2b814b34/baseline/seal/raw`, 보존 spool과 WAL `baseline/seal/retained`, 최소 lifecycle 원본 `diagnostics`
- NX 원본 `/home/jetson/stratadrive/m12-2r-164048f5/results/<회차명>`

| 고정 항목 | SHA-256 |
|---|---|
| Host Plant | `335f4b9bb916b966fe7eff94cd9b26f0268b63efb1c499380cec9c059fc2f70d` |
| NX adapter | `7e7e72a3ff3169cf675d3bc9c20e71c731557cb2f8ce0958da6a91b22ed70118` |
| overlay Carla module | `52914f664ee7eb2d7ecef397c9c1df8908895050d7377d7826c699d7363cbd31` |
| 원래 Carla module | `099f15274e768049c774166b17eb55838e672f9098f7d9e9f89aeddab6f81134` |
| PhysXVehicles | `f036d6c03ac51347d076e64dc827787f693685da5451cd552cde536227a6b3ce` |
| 동결 launcher | `1fd1352502a591cb76867c750bdb7dd8d20866017040400a5640e9900b02c4c9` |
| 동결 runtime.env | `24969d34dbc3e81da78a296a7c2d6bd31a8defe8d734d2883662af4ae4e1ff85` |

```bash
root=/e/stratadrive-m12-lifecycle-2b814b34
raw="$root/baseline/seal/raw"
frozen=/e/stratadrive-m12-clock-80b00dec/candidate3
python3 deploy/m12_2r/audit_repeats.py "$raw"/m12k3-long{22,23,24} --ticks 4900 --plateau-ms 30000
python3 deploy/m12_2r/independent_results.py "$frozen/raw/m12k3-short01" --ticks 800 --plateau-ms 500
python3 deploy/m12_2r/independent_results.py "$raw/m12k3-curve23" --ticks 4900 --plateau-ms 30000 \
  --route tests/integration/carla/scenarios/m8_curve30_v1.json
python3 deploy/m12_2r/inspect_interrupted_release.py "$raw/m12k3-endurance31"
```

기존 승인 경로에서 동결 빌드를 재실행한다. 절대경로와 인덱스는 기존 원본과 겹치지 않게 지정한다.

```bash
new="$root/replay-$(date +%Y%m%d-%H%M%S)"
bash deploy/m12_2r/prepare_clock_replay.sh "$frozen" "$new"
(cd "$new/source" && bash "$new/seal/run" long 91)
```
