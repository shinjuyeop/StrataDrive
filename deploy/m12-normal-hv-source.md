# 정상 주행 중 Drive HV의 물리 원천

**기존 회로 센서로 Drive HV를 교체해서 얻을 수 있었던 권한 여유는 0ms였다.** 기준 커밋 `e530d01c`에서 새 Host–Orin NX–CARLA 시험 2회와 보존된 영상 시험 5회를 대조했다. 정상 적용된 7,298개 물리 프레임의 NX 수신 Actual 73,029건 모두에서 Drive HV와 회로 센서가 같은 전압·준비 상태, 취득 신원 및 가장 오래된 입력 시각을 가졌다. 프레임 중간의 actuator 발행에서도 두 전기 관측의 원천은 그대로였다. 이번 단계에서는 두 채널을 비교하는 감사를 구현하고 운영 프로파일은 기존 값으로 유지했다. [회차별 원자료 식별자와 결과](m12-normal-hv-source.json)

## 관측과 인과관계

Host의 1ms actuator 실행은 조향·압력·토크 응답을 전진시킨다. 전압과 실제 접촉기 위치를 소유한 회로는 UE가 끝낸 물리 구간의 320개 solver 표본, 실제 토크와 코일 출력으로 EV를 정산할 때 전진한다. Host는 회로의 센서 관측을 Power 채널에, 같은 회로 상태에서 도출한 전압과 준비 비트를 Drive 채널에 담는다. 준비 비트 비교에는 실제 주 접촉기 양쪽의 닫힘과 300V 기준을 사용했다. 보호 선택 후의 종료 전용 관측은 별도의 적용 증거와 권한을 사용한다. [회로 상태와 센서 생성](../simulation/power/power_model.cpp) · [Drive·Power 관측 및 정산](../tests/integration/carla/m7_1h/actuator_electrical.cpp) · [보호 중 전기 관측](m12-4-protected-hv-off.md)

감사는 실제 정상 물리 receipt를 기준으로 NX가 받은 같은 Actual의 두 채널을 디코드한다. 모델 epoch·sequence·원래 취득 시각·dependency, 전압과 접촉기를 대조한다. Host의 EV 원천 기록, 직전 wheel 취득과 Drive 고장 snapshot도 연결한다. 각 프레임에서 가장 오래된 적용 proof 원천은 실제 구간 시작 wheel과 동률이었다. 수신 시각이나 1ms 서비스 시각으로 원천을 교체하지 않았다. [분석기](m12_2r/audit_normal_hv.py) · [원래 Host 원천 매칭](../tests/integration/carla/m7_1g/remote_wall_plant.cpp)

| 비교 회차 | 정상 물리 프레임 | 같은 전압·준비·원천을 가진 NX 패킷 | 30초 정속 |
|---|---:|---:|---:|
| 기존 50Hz A / B / C | 550 / 0 / 3,430 | 5,511 / 0 / 34,301 | 1/3 |
| 기존 100Hz A / B | 2,322 / 802 | 23,225 / 8,044 | 0/2 |
| 신규 100Hz S1 / S2 | 15 / 179 | 147 / 1,801 | 0/2 |

50Hz B는 정상 진입 전 종료됐다. 정상 적용된 프레임 중 NX 원본에서 짝을 찾지 못한 프레임은 0개였다. 재전송된 관측을 새 물리 표본으로 세지 않았다. [기준 비교](m12-controller-100hz.md)

**기존 100Hz B의 frame 1082에서는 HV dependency가 실제 최초 거부였다.** Drive가 본 값은 399.978V, 취득 age는 17.680ms였고 두 채널 모두 dependency age는 30.175ms였다. 그 원천은 frame 1081의 wheel이었다. Drive fault 뒤 0.198~0.750ms에 Host가 NX 권한 회수를 관측했다. 다음 frame 1083의 물리 취득 완료는 Drive fault보다 11.528~12.107ms 늦었고 NX 수신은 14.870ms 늦었다. 이 프레임에서는 취득 후 전송 시간을 전부 제거해도 원래 30ms 기한을 맞출 수 없었다. 새 원천을 만들려면 물리 취득 자체가 앞당겨지거나, 구간 정산과 독립적으로 전압과 접촉기를 실제로 전진·관측하는 모델이 필요하다.

## 같은 실행물로 다시 측정한 두 회차

Town04_Opt 0.5m/s 곡선, RGB·Depth 960×576@10Hz, D-FINE Nano shadow, 기본 실행 위상, 조기 Outputs 비활성, deferred GPU readback으로 실행했다. Controller 100Hz 후보, 물리 10ms·320 solver, 30/30ms, reserve 2ms 및 기존 watchdog을 사용했다. 두 회차 모두 4,900개 물리 프레임, 영상·추론 490/490과 만료 정상 적용 0건을 확인했다. 첫 회차가 목표 속도 대역에 도달하기 전에 종료돼 동일 조건을 한 차례 더 실행했다.

| 회차 | 정상 주행 / 속도 대역 | NX 첫 배치 여유 p05 | UE 정상 staging 여유 p05 | 첫 보호 프레임 | Host 보호 이후 Drive HV 만료까지 |
|---|---:|---:|---:|---:|---:|
| S1 | 0.141s / 0s | 3.701ms | 2.065ms | 309 | 11.575~12.201ms |
| S2 | 1.785s / 0s | 4.605ms | 2.674ms | 468 | 5.235~5.871ms |

표의 UE p05는 실제 승인된 프레임에 대한 수치다. 아래 거부 후보는 같은 물리 프레임과 원래 expiry로 별도 대조했다. 두 회차 모두 30초 정속과 공동 인수에 실패했다.

- **S1.** 후보 1842의 NX 발행→Host wire는 4.546~5.171ms였다. UE ingress에서 4ms proof 신선도 여유가 −1.228ms였고 `native_ingress_context`로 거부됐다. 원래 다음 물리 구간의 admission 여유도 NX 발행 시 이미 −0.835ms였다. Host는 frame 309 예정 release보다 0.873ms 일찍 보호를 선택했다.
- **S2.** 후보 4621은 Host 도착 시 +0.834ms였으나 세 Actual 모두 배분보다 0.783ms 앞섰다. 4622는 Brake Actual이 여전히 이전 표본이었다. 세 Actual이 모두 새 배분 이후인 4623은 NX 발행 +0.514ms, Host 도착 −0.286ms, 첫 UE preview −0.407ms였다. 해당 root에서 배분까지 13.803ms가 걸렸고, 이 중 새 wheel 대기는 4.195ms였다. 다만 당시 보유한 frame 466 wheel을 그대로 사용하면 frame 468의 예정 release에서조차 **wheel 하나만으로 1.555ms 부족**하다. 이 계산은 원래 wheel source의 30ms와 그 release 세대의 보수적 clock 상한·12ms를 사용했다.

S2와 기존 100Hz A는 새 배분과 실제 세 피드백이 함께 도착하는 시점을 개선할 근거가 된다. 다음 비교의 대상은 frame 467과 같은 새 wheel·pose가 Central에 준비된 시각부터 첫 적격 세 Actual이 UE에 도착하기까지다. wheel 대기를 없앨 때는 이전 wheel의 더 이른 만료도 함께 계산해야 한다. 50Hz Reference와 최종 직선·곡선 인수 판정은 기존 결과를 따른다.

후속 회차에서는 [100Hz Controller의 같은 슬롯 입력 재확인](m12-controller-input-wait.md)을 구현하고 같은 곡선에서 대조했다.

## 검증·재현

신규 두 회차 모두 이전 100Hz 시험과 동일한 Host·NX·UE 실행물을 썼다. 각 회차 후 원래 UE 모듈을 복원했고 SHA-256은 `099f15274e768049c774166b17eb55838e672f9098f7d9e9f89aeddab6f81134`였다. 물리 실행 중에는 기존 wire 기록만 사용했고 분석은 종료 후 수행했다.

분석기 경계 시험 5/5, bounded clock 8/8, 공급 공백 경계 4/4, CARLA clock·Drive/Power 관련 native 시험 24/24가 통과했다. 공통 Power 디코더 변경 전후로 보존된 wheel·HV·coil 입력 상실과 보호 관측 차단 회차를 재생해 전체 고장 감사 결과가 일치함을 확인했다. 세 입력 상실은 물리 정차·HV-off가 성립했고, 보호 관측까지 차단한 대조에서는 기존대로 개방이 차단됐다. 신규 물리 고장 주입은 이번 정상 관측 비교에 포함하지 않았다.

```bash
root=/e/stratadrive-m12-4
run="$root/m124-hs-curve-hvsource-s2"
python3 deploy/m12_2r/audit_normal_hv.py "$run"
out=$(mktemp -d)
python3 deploy/m12_2r/allocation_phase.py "$run" "$out/slots.jsonl" > "$out/phase.json"
python3 deploy/m12_2r/end_to_end_budget.py "$run" "$out/slots.jsonl" "$out/selected.jsonl" > "$out/budget.json"
python3 deploy/m12_2r/command_supply.py "$run" "$out/gates.jsonl" > "$out/supply.json"
python3 -m unittest discover -s deploy/m12_2r -p test_normal_hv.py
```
