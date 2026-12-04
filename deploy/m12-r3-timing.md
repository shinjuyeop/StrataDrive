# M12-2R R3 시간 계약

기준은 `38d34401`이다. e26에서 기존 root 32727751161017의 원래 종료는 32727781161018(NX ns)이었다. allocation 32727770955327이 이 root를 다시 사용했다. 새 root(32727771161017)가 생성되자 앞선 Front→Rear 거래가 아직 진행 중이어서 전달이 보류됐다. 다음 allocation token 146이 Front에서 기록된 시각 32727781205013은 기존 support 종료보다 43,995ns 늦다. Front gateway 보호는 32727781207701, Rear는 32727781208277, Drive upstream protection은 32727781260823이었다. e16은 별도로 Host의 다음 구간 수용 정체 뒤 Drive가 로컬 HV dependency 30.086ms에서 보호를 선택했다.

## 구현 전 선택한 계약

정상 후보의 전체 10ms prospective 검사, 2ms staging 여유, 30ms HV, 원본 P05·root·grant 기한은 유지한다. 다음 50Hz root가 곧 예정되어 있고 이전 하위 명령으로 그때까지 전달 여유가 있으면 allocator를 잠시 대기시킨다. 새 root의 계산·수용이 실패하면 기존 보호와 만료가 작동한다. 하위 재발행으로 부모의 수명을 늘릴 수 없다. 더 짧은 물리 구간은 320-bin solver와 EV 동등성의 별도 검증이 필요해 이 시험에는 채택하지 않는다.

정상 권한과 독립인 Host 기계 보호를 종단 wall profile에 연결한다. 정상 수용을 경험한 후 다음 release에 사용할 수 있는 정당한 명령이 없거나 원격 서비스·링크가 상실되면 terminal latch를 건다. 최초 INIT 대기 중에는 정상 권한을 가정하지 않는다. 보호는 기존 1ms actuator 모델의 조향 유지·1MPa 제동 요청과 Host 토크 차단을 사용한다. 보호 표본은 Host monotonic이며 별도 origin으로 기록한다. 보호는 정상 ECU 증거 또는 새 epoch가 될 수 없다. 물리 writer, 10ms grid, 320-bin work와 WAL writer는 동일하다. 수용 조건은 실제 제동 압력·zero torque·연속 물리 receipt·EV 정산의 독립 일치와 정상 재진입 0회다. 물리가 정지한 구간은 제동 성능에서 제외한다.

## 기존 원본의 인과 시간축

Host와 NX monotonic ns는 서로 다른 원점이다. 최초 ping 8회의 네 타임스탬프로 NX−Host offset의 교집합을 구하고 양 끝에 각각 1ms를 더한다. 센서 view는 하한, 물리 종료는 상한을 사용한다. 송신은 send 직전 캡처, 수신은 완성 레코드 캡처다.

| 마지막 정상 Drive 경로 (monotonic ns) | e16 · frame 532 | e26 · frame 515 |
|---|---:|---:|
| Host 실제 바퀴 취득 | 901453652371031 | 902488245707798 |
| 같은 바퀴를 포함한 최초 Host Actual 송신 | 901453652571973 | 902488246018518 |
| 해당 레코드 NX 수신 | 31693160779576 | 32727758303810 |
| 해당 바퀴를 본 최초 Drive body release | 31693161995948 | 32727760260213 |
| SpeedPI 입력 바퀴 source (NX view) | 31693158837232 | 32727746847332 |
| 부모의 원래 release / 계산 완료 이벤트 | 31693162534035 / 31693162542595 | 32727751161017 / 32727751365465 |
| allocation source | 31693162546563 | 32727760963859 |
| Rear가 Zone 요청을 수신 | 31693164059204 | 32727762631163 |
| Drive 명령 수용 완료 | 31693164207115 | 32727762682045 |
| Drive Actual에 인코딩된 센서 source | 31693163980235 | 32727762508879 |
| 같은 Actual의 Zone SDK send / Central SDK enqueue | 31693167281454 / 31693167924234 | 32727765638907 / 32727766400508 |
| Central 수용 확인 상한 · proof 조립 | 31693168194453 | 32727766718409 |
| NX proof 송신 / Host 수신 (각자의 시계) | 31693168243991 / 901453661042590 | 32727766754155 / 902488255026753 |
| Host 수신 때 보수적 물리 종료 · NX | 31693181844497 | 32727780226929 |
| 가장 빠른 exclusive expiry · NX | 31693184980236 | 32727781161018 |
| 수신 시 전체 구간 여유 | +3.136ms | +0.934ms |
| 수용에 사용한 NX gate 시각 | 31693168194453 | 32727766718409 |
| 실제 Host 물리 적용 | 901453661246441 | 902488255176627 |

각 Leaf·명령·후보의 경로는 commands.csv, Host까지 나오지 못한 Central batch는 dispatched.csv, 수용·미적용 및 개별 제한은 proof.csv에 있다. CAN 명령 송수신과 일치하는 Leaf 출력 게시도 별도 열이다. Actual source는 센서 취득 시각이다. 과거 캡처에는 ECU 내부 P05 인코딩 및 Zone CAN Actual 수신 시각의 독립 타임스탬프가 없다. 이 구간은 Leaf 실행·출력과 Zone SDK 송신으로 한정한다. Central SDK 큐에 들어온 뒤 receiver가 실제로 선택한 것은 proof 조립 시점까지 확인된다. 중간 단계가 고유하게 매칭되지 않으면 빈칸이다. 실제 admission·적용은 receipt가 있는 frame만 집계한다.

| 과거 회차 | 서로 다른 Drive 명령 수 | 명령 수명 (ms) | 생성→최초 Host 도착 상한 (ms) | 최초 도착 때 남은 명령 수명 (ms) | 생성→실제 적용 상한 (ms) | 전체 구간 여유 ≥0 후보 / 전체 |
|---|---:|---|---|---|---|---:|
| e16 | 32 | 19.565 / 20.698 / 22.434 | 6.749 / 7.269 / 7.772 | 12.199 / 13.663 / 15.646 | 6.995 / 7.434 / 8.022 | 104 / 534 |
| e20 | 3 | 10.147 / 19.981 / 21.459 | 7.194 / 7.197 / 7.357 | 2.790 / 12.787 / 14.262 | 7.369 / 7.619 / 7.869 | 5 / 291 |
| e23 | 2 | 20.207 / 20.402 / 20.598 | 9.113 / 9.170 / 9.227 | 11.094 / 11.232 / 11.371 | 정상 적용 0 | 0 / 296 |
| e26 | 5 | 10.206 / 20.197 / 21.331 | 6.703 / 7.263 / 7.527 | 2.783 / 12.934 / 14.437 | 6.866 / 7.382 / 7.677 | 13 / 83 |

세 수치는 최소 / 중앙 / 최대다. 마지막 열은 proof에 담긴 모든 expiry의 수치 비교다. 정체 후 같은 명령을 담아 발행한 레코드도 분모에 든다. 네 회차의 전체 후보 여유 중앙값은 각각 −3.300, −76.207, −79.380, −4.355ms다.

- **e16**은 frame 532 뒤 다음 10ms를 열 command span이 부족했다. 물리 정체 뒤 held HV의 취득 age 18.267ms와 선행 dependency 11.819ms가 합쳐져 Drive가 30.086ms에서 보호됐다.
- **e20**은 Central allocation의 기존 support 만료가 먼저였고 당시 Drive HV dependency age는 24.925ms였다. **e23**은 grant·바퀴·명령의 전체 구간을 만족한 정상 후보가 0개였다. 정상 적용 없이 held HV가 30.106ms에 이르렀다.
- **e26**은 frame 515의 Drive seq 3 이후 같은 부모로 다시 배분했다. Front/Rear batch 141/142가 진행되는 동안 새 부모의 전달이 밀렸다. 다음 Front batch 146 도착은 기존 support 종료보다 43.995µs 늦었다. 최초 보호는 Front gateway CommandExpired이고 Rear가 576ns 뒤따랐다. Drive upstream 보호 시점의 HV age는 25.008ms였다.
- e16과 e26의 설치 UE 모듈 해시는 같았다. e16 이후 SpeedPI release 분리, EV source 복원 및 management/allocation 스케줄 변경은 이전 보고서에 있다. e16 당시 독립 ARM64 실행 파일과 dirty source 전체의 스냅샷이 없어 비트 단위 재현은 미확인이다. 이번 구동은 아래 해시의 새 빌드에서 재현했다.

## 실행 주기와 충족 가능성

| 경계 | 실행 및 유효 조건 |
|---|---|
| ECU owner / 독립 monitor | 2ms 기회, 각 deadline 4ms. 내부 서비스 wake 200µs. release·시작·종료·thread CPU·감시 결과를 별도 기록 |
| 제어 / management / allocation | SpeedPI 20ms, management와 allocation 각 10ms, permission support 18ms. SpeedPI wheel 입력 최대 age 60ms. 원래 부모·입력 기한에 하위 부모 source+30ms 조건도 적용 |
| Leaf / Plant | 세 motion Leaf 기본 5ms, Power 10ms, BMS 20ms. NX proof 서비스 최소 간격 0.5ms, Host fd 수신 또는 0.5ms wake. actuator 1ms, CARLA 단일 writer 10ms, 320 solver bin |
| 세션 / Actual | 같은 application·enable, 8-role release ACK, 7 endpoint가 수용한 같은 60ms run credit, 10ms 갱신, live mask 255. proof worst age ≤4ms, 세 Actual skew ≤10ms, Actual과 바퀴 각각 ≤30ms |
| 정상 명령 / 전원 | 원래 Leaf·부모 expiry는 exclusive. 명령과 부모 source 각각 ≤30ms, oldest input ≤70ms. BMS AllowNormal의 grant·부모 기한, 각각의 source ≤50ms, 원래 입력 ≤70ms. Drive capability source ≤30ms·원래 입력 ≤70ms. Drive HV 취득과 선행 dependency 각각 30ms |
| prospective / apply | 10ms 물리+2ms reserve+clock 상한까지 검사. inclusive age 한계는 정수 ns에서 source+budget+1의 exclusive 시각으로 환산. 수신 margin = min(exclusive limits) − 1ns − (Host arrival + offset upper + 12ms). proof age·수신 순서·epoch·P05·인과관계는 별도 전제. 실제 stage 및 PrePhysics에서 다시 검사 |

캡처된 원본 후보 순서를 유지하고 첫 후보 대비 물리 release를 0~9ms에서 1ms씩 옮겼다. e16은 측정된 전송에서 위상별 0~16/32, 지연 2ms 추가 시 최대 7개였다. NX 송신을 도착으로 하고 clock 폭과 전달 시간을 0으로 놓은 가정에서는 일부 위상에서 32/32였다. e26은 실측 0~3/5, 지연 1ms 추가 시 최대 2/5였다. e23은 실측 모든 위상에서 0개였다. 이는 기존 trajectory에서 최신 후보의 정적 자격을 계산한 결과다. 다른 위상에서 생성될 새 바퀴나 stateful 수신기 결과를 예측하지 않는다. 주기의 정수비만으로 10ms 실행이 불가능하다는 근거는 없고, 모든 위상에 대한 연속 공급 보장도 확보하지 못했다.

배치 직렬화, 다음 Leaf body까지의 대기, proof 수송, clock 폭이 같은 여유를 소모했다. 세대가 교차하는 동안은 실제 Central이 선택한 Actual의 causal sequence와 같은 credit 세대를 요구한다. 세대 차이만으로 최초 실패의 원인을 확정할 수 없다. 더 빠른 전송 역시 e26의 이미 만료된 부모를 복구하지 못한다.

녹색 점은 실제 물리에 적용된 후보이며 빨간 수평선은 도착 시 다음 구간의 여유가 0인 경계다. e23은 실제 수용이 없어 최초 후보를 시간 원점으로 사용했다.

![기존 네 회차의 마지막 수용 전후 명령 여유](m12_2r/figures/r3-baseline-admission.png)

## 구현 및 같은 빌드의 독립 반복

1. Central은 다음 SpeedPI release까지 2ms 이내이거나 이미 도래했고, 현재 downstream 명령으로 그 시각 이후까지 5ms가 넘는 전달 여유가 있을 때 allocation을 대기시킨다. 실제 부모 갱신 뒤 배분한다. 새 motion Leaf 이벤트 경로는 실제 새 센서와 유효 명령, body 간 최소 1ms 간격을 요구한다. 5ms 절대 격자는 계속 돈다.
2. Central은 실제 DriveReceiver의 바퀴가 0.50±0.05m/s에 500ms 이상 머문 뒤 기존 NormalStop을 요청한다. 세 Leaf가 수용한 StopLease 원본 요청·응답을 짝으로 전달하고, Host가 기존 stationary admission으로 세 역할의 lease·CRC·token·epoch·causal sequence·0Nm·바퀴·압력을 검사한다. 정상 구동과 정지 인계를 구분해 집계하며 WAL에 원본을 남긴다.
3. 다음 구간을 원래 기한까지 수용할 수 없거나 세션·링크를 상실하면 Host는 terminal 보호를 선택한다. 기존 Host 1ms 기계 모델, 10ms 물리 및 EV 정산은 계속된다. 보호 source·선택 시각·압력·각도·Power coil과 물리 receipt를 대조한다. 링크가 끊긴 뒤에도 Host는 새 물리를 취득한다. NX 수신은 연결이 살아 있던 부분까지만 입증된다. 같은 epoch 정상 재진입은 0회였다.

같은 UE·Host·ARM64 바이너리로 세션을 세 번 시작했다. 매번 8-role release·BMS 승인·양의 정상 구동과 차체 가속을 관측했다. 목표는 0.5m/s다.

| 최종 회차 | 정상 구동 / 정지 인계 / Host 보호 | 최대 전진 (m/s) | 목표 대역에 머문 차체 연속 시간 | 마지막 정상 전진 (m/s) | NormalStop 요청→Complete | 결과 |
|---|---|---:|---:|---:|---:|---|
| r3j | 478 / 62 / 174 | 0.492959 | 660.000ms | −0.000442 | 1.876s | 실제 정지 인계·HV-off·Complete, 종료 오류 |
| r3k | 478 / 60 / 178 | 0.492963 | 659.998ms | −0.000442 | 1.856s | 실제 정지 인계·HV-off·Complete, 종료 오류 |
| r3l | 394 / 0 / 317 | 0.492963 | 660.143ms | +0.336123 | 미도달 | 감속 중 정상 권한 상실 |

각 회차 총 800구간이며 나머지는 INIT다. e16 대비 정상 구동은 +447 / +447 / +363구간, 최고 전진 속도는 약 +0.472m/s였다. 세 회차 모두 최대 정상 구동 토크는 146.8Nm로 e16보다 1.0Nm 낮았다. 정상 정지 요청 직후 차체는 약 0.489m/s였다. 정상 압력 최대 0.30MPa는 V1 모델의 총 마찰 제동 토크 300Nm, 바퀴당 75Nm에 해당한다. j/k에서는 요청 약 1.25s 후 마지막 정상 표본이 0Nm, 0.10MPa였다. 첫 정지 인계와 마지막 인계에서 네 solver 바퀴가 모두 0이었으며 마지막 차체 속도의 절댓값은 0.00006m/s 이하였다. PowerDown 뒤 held HV 26.877 / 26.881V, inverter ready false와 Central Complete를 확인했다.

**r3l에서 감속이 중단된 순서.** frame 897 뒤 후보 8128은 정상 값과 세션을 갖췄지만 세 Leaf 명령·grant의 전체 구간 여유가 −0.137ms였다. 8129·8130은 −0.820 / −1.225ms였다. frame 897의 WAL에 기록된 기존 권한 종료는 Host 904357706093001ns, Host 보호 선택은 904357706319072ns였다. frame 898은 독립 보호 물리이며 적용을 NX로 투영한 상한도 Drive 최초 fault보다 1.659ms 앞섰다. Drive가 frame 897의 held HV에서 취득 age 17.702ms + 선행 dependency 12.308ms = 30.011ms를 기록했다. 898의 새 센서는 fault 0.675ms 전 NX Plant에 도착했지만 Drive가 이를 가지고 실행한 다음 body에는 이미 fault가 기록됐다. 이후 Rear gateway와 Central management가 보호를 선택했다. 마지막 정상 속도 0.336m/s에서 Host 보호 선택→첫 보호 적용 0.778ms, 1MPa 144.557ms, 차체 절댓값 ≤0.001m/s와 네 바퀴 정지 최초 동시 관측 264.558ms였다. 이 자연 발생 전환은 계획된 고장 주입 R4에서 제외했다.

| 최종 회차 | 진행 중 sim/wall | bind→close sim/wall | tick p50 / p95 / p99 / max (ms) | 정상 oldest actuator·wheel age 상한 최대 (ms) | span ≥0 후보 / 전체 | 4ms 기회 미충족 / 전체 |
|---|---:|---:|---|---:|---:|---:|
| r3j | 1.00048× | 0.35566× | 10.000 / 10.462 / 11.450 / 11.661 | 12.215 | 3,289 / 7,960 | 15,096 / 71,550 |
| r3k | 1.00052× | 0.34452× | 10.000 / 10.490 / 11.409 / 11.594 | 12.422 | 3,091 / 7,960 | 15,448 / 71,552 |
| r3l | 1.00049× | 0.39195× | 10.000 / 10.694 / 11.044 / 13.797 | 14.554 | 2,029 / 7,075 | 26,935 / 71,548 |

세 회차 합계 2,400/2,400 실제 물리·320-bin solver·EV 정산, 만료 정상 적용 0, grid skip 0이었다. bind→close에는 원본 회수도 포함한다. 서버 기동부터 종료까지는 54.23 / 54.93 / 48.87s였다. 전체 4ms 분모에는 ECU가 이미 quiesce한 뒤에도 Host 보호 물리가 진행한 구간이 들어 있다. 각 owner의 원래 quiesce까지 완결된 감시 창은 56,420 / 56,068 / 44,578개였고 위반 0개였다. 기록된 watchdog trip도 0개다. 시험 전체의 4ms 커버리지는 미충족이다.

j/k에서는 Central 수신 큐가 Complete 뒤 각각 17.154 / 17.176ms에 넘쳤다. NX supervisor가 Plant를 먼저 종료해 Host End가 도착하지 않았으며, 종전 NX 시험 판정은 SimpleVehicle의 physical.csv 및 프로세스 시작 시 배치도 요구한다. 세 회차 모두 CARLA exit 0, NX fixture exit 1이다. 두 번의 물리적 정상 정지와 fixture 전체 결과를 각각 기록했다. l은 이 종료 문제에 앞서 정상 주행 자체가 끊겼다.

개발 중 r3a/c는 정상 1구간, r3d는 24구간·97Nm, r3e는 256구간·최대 0.30042m/s였다. r3b/f는 WAL producer/큐 실패로 정상 종료와 마지막 정산을 검증할 수 없었다. r3g/h는 정상 479구간과 목표 대역 유지·감속을 달성했지만 stationary proof 연결 전이라 정지 인계를 입증하지 못했다. r3i는 정상 적용 전 HV age 30.012ms에서 실패했다.

![최종 세 회차에서 마지막 정상 수용 전후의 명령 여유](m12_2r/figures/r3-final-admission.png)

## 판정과 회귀

- **R2 PASS.** 독립 ARM64 ECU PID 8개, 실제 SOME/IP·격리 SocketCAN/P05, 단일 CARLA 물리 writer, 같은 차체 wheel의 NX 환류와 양의 정상 토크를 세 번 재현했다.
- **R3 FAIL.** 세 번 모두 가속·정속을 확인했고 두 번만 정상 정지 인계를 마쳤다. 세 번째 정상 주행 실패와 종료 문제로 반복 성공 조건이 깨졌다. 30초 정상 주행 3회·곡선·2m/s·5분 시험은 선행 반복 단계에서 중단했다.
- **R4 BLOCKED**, 분산 재가입 **OPEN**. 독립 기계 보호·토크 차단·물리·EV 경로는 확인했다. Actuation/Actual/전체 링크 및 Central/Zone/Leaf 종료의 주행 중 고장 주입은 R3 통과 이후다. Zone SourceProtection과 종료 중 queue overflow, 명시적 새 epoch 재승인은 남았다.
- **R5·R6 BLOCKED. R7 OPEN. M12-3 정식 착수 BLOCKED.** M960 shadow 중첩·장시간 wall 주행은 미평가다. native 회귀 1,709/1,709, 별도 M4 15/16이며 기존 실패는 TransportTraceCorrelatesOriginalAuthorityWithoutChangingPhysicalResponse다. transport wire 4/4, WAL 중단·복구, Reference receipt/commit/ACK 유실·late stream receipt를 재검증했다. 보호 압력과 stationary ACK를 각각 변조하자 모델 원본 비교와 owner CRC32C에서 거부됐다.
- **Reference 신규 실행.** 원래 CARLA 모듈과 고정 M960/GRU 조건에서 Host CARLA·NX F01 seed 11을 실행했다. 1,300 물리·EV 구간, 영상 130/130쌍, ARM64 재생 216/216, 정속 MAE 0.006401m/s, simulation/wall 0.05104×, solver work 감사 PASS다. 앞선 두 실주행은 vision timeout으로 각각 5쌍·1쌍에서 실패했다. 성공 회차는 로컬 NVMe에 기록했다. 저장장치가 실패의 유일한 원인인지는 확인되지 않았다.
- **봉인 원본 재감사.** 기존 F01/F04 seed 11/29 네 회차의 7,200구간을 audit_stream.py로 다시 대조했다. 이번 신규 실주행은 별도 한 회차다. 기존 M11·M12-2B Reference, 모델 SHA·GRU 4202/4204, LFS 35개와 두 M10 사용자 수정 파일을 보존했다. 보드에서 MAXN·schedutil을 확인했다.

다음 분석의 시작점은 r3l proof 8127→8128과 frame 897→898이다. 새 grant·명령을 가진 최초 coherent 후보가 원래 cutoff 전에 도착하는지를 Power/BMS 및 세 Leaf 게시와 대조한다. 종료 문제는 Central이 권한 철회 후 SDK 입력을 소진하는 기간과 Plant End 핸드셰이크 순서를 따로 검증해야 한다.

## 재현과 원본

Host 저장소는 `/d/shin/StrataDrive`다. 기존 e16/e20/e23/e26 원본은 `build/m12-2r-cont/`, 이번 실험과 검증 로그는 `build/m12-r3/`에 있다. `r3g`~`r3l` 및 `reference-nvme-f01-11`의 실제 저장 위치는 `/home/alswoghd/stratadrive-r3-38d34401/`이다. NX 원본은 `orin:/home/jetson/stratadrive/m12-2r-164048f5/results/` 아래에 동일한 회차명으로 남아 있다. 새 Reference run은 `2a5e7817c30efce76083743ecead9e0b`다.

| 최종 코드 및 원본 식별 | SHA-256 |
|---|---|
| NX someip_front_adapter | `b9ed1a1b68406943692d87ffce8cb38733f04d8931863483b0a867db46a78187` |
| Host m12_remote_wall_plant | `cc58025df72264eb1aa21a86fdcda4217f911bf86c827eba428d25036681c868` |
| 전용 UE / 시험 후 복원 모듈 | `84e663462162db4903b152db9fb549c4270db8dbe61659b710beb88e282dbc30` / `099f15274e768049c774166b17eb55838e672f9098f7d9e9f89aeddab6f81134` |
| r3j integrated-audit.json | `8183ba2c0a54a546092a359eeb41c8cc0349275b3573afd4530cca6f22df0491` |
| r3k integrated-audit.json | `99763ee71d0a532c995faa4776b860bd84bbf35b0a632205efcff80088bc3bc3` |
| r3l integrated-audit.json | `0939a62cb52058213876a6534d47650ba378cd5c927108c1262cfb4fae7ad739` |
| 신규 Reference solver-audit.json | `f591f28c0c43757d001547be057b69676e970dff223c98e58a42890d6693e4c1` |

Host/NX 빌드와 모듈 설치·복원은 기존 배포 절차를 따른다. run_integrated.sh는 새 Host 출력 디렉터리와 NX label을 요구하고 각 실행에서 exits.json을 남긴다. 이 profile의 기본은 800 tick, 10ms, 직선 0.5m/s다. [M12-2R 배포 및 재현](m12-2r-orin-nx.md#재현)

```bash
python3 deploy/m12_2r/timing_contract.py build/r3-original-replay build/m12-2r-cont/{e16,e20,e23,e26}
python3 deploy/m12_2r/timing_contract.py build/r3-final-replay build/m12-r3/{r3j,r3k,r3l}
python3 deploy/m12_2r/audit_integrated.py build/m12-r3/r3j
python3 deploy/m12_2r/audit_wall.py build/m12-r3/r3l/trial
python3 -m unittest discover -s deploy/m12_2 -p 'test_wire.py'
ctest --test-dir build/m12-2b-host/native -j3 -E '^M4AsyncRuntime\.' --output-on-failure
ctest --test-dir build/m12-2b-host/native -R '^M4AsyncRuntime\.' --output-on-failure
```

재생에는 Python 3·Matplotlib가 필요하다. 새 결과는 `build/m12-r3/baseline-report/`, `launch-report/`, `stop-report/`에 있다. 각각의 admission-margin.png는 전체 시간축, last-admission.png는 마지막 정상 수용 후보 전후 35ms다. 최종 분석 도구는 proof.csv에 실제 stage의 NX gate 시각과 시계 하한이 수신으로 좁혀진 경우의 Host stage 구간도 출력한다. 이 열을 포함한 재생은 `build/m12-r3/stage-baseline/`과 `stage-final/`에 있다. 각 회차의 CSV·JSON, trial/trace.jsonl, native-wire.bin, native-ev.sqlite, native-brake.csv, NX carla-wire.bin·P05·SDK·watch에서 수치를 추적할 수 있다. 실제 분산 Reference 실행과 ARM64 replay·stream·solver 감사 명령은 `build/m12-r3/reference-nvme`에 있다.

후속 정상 종료·장시간 반복 및 실제 고장 주입 원본과 판정은 [R3 안정화 보고서](m12-r3-stabilization.md)에 있다.
