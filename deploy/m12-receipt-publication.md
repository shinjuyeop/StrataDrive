# CARLA 물리 취득 후 receipt 게시와 NX 전달

기준은 `b09f6d3a`다. 기존 100Hz R02에서 Drive는 frame 838의 HV dependency age **30.119ms**에서 먼저 보호를 선택했다. 새 frame 839는 그보다 **3.493~4.174ms 앞서** 물리 취득을 완료했다. Host와 NX가 보존한 Actual 6510의 바이트는 일치한다. [기존 R02의 원본 식별자](m12-controller-input-wait.json)

| R02 frame 839의 구간 | 시간 |
|---|---:|
| 물리 취득 완료 → UE가 공유 receipt 게시 | 2.059ms |
| UE 게시 → Host 읽기 | 0.280ms |
| Host 읽기 → EV 정산 완료 | 0.217ms |
| EV 정산 완료 → Host wire | 0.022ms |
| Host wire → NX wire | 1.582~2.269ms |
| NX wire 도착 → NX 디코드 기록 | 0.003ms |

R02 정상 프레임의 취득 완료→게시 p95는 **0.434ms**, p99는 **0.541ms**였다. 839의 **2.059ms는 이 회차의 정상 프레임 최댓값**이다. Host 서비스 폴링만 조정했을 때 줄일 수 있는 시차는 게시 이후의 0.280ms에 한정된다. 외부 전송 비용과 같은 프레임의 UE 내부 처리 비용은 별도로 측정한다. [Host 공급 분석](m12_2r/audit_host_supply.py)

## 계측과 변경

기존 공급 계측을 켜면 다음 receipt에 이전 프레임 번호와 함께 원래 명령 proof 변환 완료, solver 검증·기록 완료, JSON 인코딩 시작·완료, receipt 큐 등록, 공유 게시 시각, receipt 바이트 수가 남는다. 이 관측은 실제 wheel·pose의 취득 시각과 독립이다. Host와 NX의 단조 시각 비교에는 기존 bounded clock을 적용한다.

`STRATADRIVE_M12_COMPACT_WALL_RECEIPT=1`은 remote wall streaming receipt의 JSON에서 서식용 공백을 생략하고, 출력 배열의 크기를 한 번에 확보해 소문자 hex를 쓴다. 원래 CAN 패킷, 값과 시각, solver 원본과 receipt 스키마를 보존한다. 원래 순서대로 spool에 solver·receipt를 등록한 뒤 공유 메모리에 게시한다. 두 변경의 비용은 proof 준비와 JSON 인코딩 시간으로 측정했다. 모듈은 바인딩 응답에 실제 적용된 옵션 값을 기록한다. [UE receipt 경로](../tools/carla/m7_nodrive/M7NoDrivePort.cpp)

동일한 계측 모듈로 Town04_Opt 0.5m/s 곡선, RGB·Depth 960×576@10Hz와 D-FINE Nano shadow 조건을 비교했다. 양쪽 모두 R02와 같은 100Hz Controller와 같은 슬롯 재확인, 기본 배분 위상, deferred GPU readback, 조기 Outputs 비활성을 사용했다. 물리 10ms·320 solver, 30/30ms 입력과 2ms reserve, 4ms proof 검사와 기존 독립 보호를 유지했다.

## 실측 결과

| 회차 | 정상 / 정속 (s) | Receipt 중앙값 (B) | 취득→proof p95 (ms) | JSON 인코딩 p95 (ms) | 취득→게시 p95 / 최대 (ms) | 취득→첫 NX Drive 상한 p95 (ms) | 공동 인수 |
|---|---:|---:|---:|---:|---:|---:|---|
| C01 대조 | 29.772 / 26.720 | 13,124 | 0.037 | 0.311 | 0.455 / 0.841 | 2.889 | 실패 |
| R01 간결 출력 | 34.281 / 30.170 | 11,781 | 0.030 | 0.307 | 0.440 / 0.930 | 3.018 | 통과 |
| R02 간결 출력 | 14.821 / 11.770 | 11,743 | 0.028 | 0.279 | 0.416 / 0.667 | 2.964 | 실패 |
| C02 대조 | 3.864 / 0.810 | 13,102 | 0.034 | 0.304 | 0.446 / 1.959 | 2.998 | 실패 |

정상 프레임의 receipt 크기는 약 10% 줄었다. 취득→게시 p95는 대조 **0.446~0.455ms**, 후보 **0.416~0.440ms**였다. 게시 이후 Host 읽기와 양단 전달까지 합친 첫 NX Drive 도달 상한의 p95는 두 조건에서 겹쳤다. 후보는 30초 정속과 정상 종료를 1/2회 달성했다. 간결 출력은 기본값이 꺼진 비교 옵션으로 둔다. [회차별 원본 해시와 단계 분포](m12-receipt-publication.json)

- **C02.** 보호 직전 frame 678에서 취득→게시 1.959ms 중 **1.453ms**가 JSON 인코딩에 들어갔다. 앞선 R02 frame 839에는 구간 계측이 없었으므로 두 프레임의 지연 원인은 각각 판단한다. C02의 다음 프레임에서 후보 8131의 승인 여유는 NX 발행 **+0.239ms**, Host 도착 **−0.486ms**, UE preview **−0.702ms**였다.
- **R02.** frame 1773의 후보 26559는 NX 발행 시 **+1.729ms**였지만 NX 발행→Host wire가 **4.337~4.706ms**였다. UE ingress에서 전체 구간 여유 **−3.068ms**, 별도 4ms proof 신선도 여유 **−0.803ms**로 보호가 선택됐다. NX Drive가 나중에 기록한 HV 값의 의존성 age는 21.632ms였다. 이 회차의 첫 경계는 NX→Host 방향의 정상 Outputs 수신이었다.

기존 HV 실패에서는 Host→NX Actual이 늦었고, 이번 후보 실패에서는 NX→Host Outputs가 늦었다. 두 관측 모두 순수 네트워크 시간과 송·수신 프로세스의 실행 대기를 포함한다. 다음 측정 지점은 같은 원본 레코드의 소켓 송신과 수신, 양쪽 owner 실행 시각이다.

## 보호와 재현

곡선 네 회차 모두 카메라·AI 490/490, 물리 4,900프레임과 정상 적용 만료 0건을 확인했다. 후보를 켠 직선 wheel 상실 시험은 주입부터 **24.324ms** 검출, **24.912ms** 토크 0, **639.179ms** 정지를 기록했다. 정지 거리 2.809cm, 정지 유지, 접촉기 개방, NX HV-off, 물리 정산과 일치하는 EndAck를 확인했다. 다섯 회차에서 같은 계측 모듈을 사용했고 매번 원래 모듈을 복원했다.

관련 native 41/41, WAL 6/6, 레코드·시간·구조 관련 Python 회귀 33/33을 통과했다. 감사의 `focused_frame`은 정수 ns로 원본 차이와 시각을 제공한다. 분포는 회차별·구간별로 계산했다.

```bash
base=/e/stratadrive-m12-4
python3 deploy/m12_2r/audit_host_supply.py "$base/m124-hs-curve-wheel-r02" --frame 839
python3 deploy/m12_2r/audit_host_supply.py "$base/m124-hs-curve-receipt-c02" --frame 678
out=$(mktemp -d)
python3 deploy/m12_2r/command_supply.py "$base/m124-hs-curve-receipt-r02" "$out/gates.jsonl"
python3 deploy/m12_2r/audit_fault.py "$base/m124-hs-hvoff-straight-receipt-r-loss"
```

실행 wrapper, 계측 모듈 manifest와 전체 감사 출력은 원본 루트의 `receipt-b09f6d3a`에 있다.
