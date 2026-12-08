# M12 정상 명령 공급과 UE의 최초 거부 경계

2026-12-08. 기준 커밋은 `1300242d`다. Town04_Opt 곡선에서 목표 0.5m/s, 4,900개 물리 프레임, RGB·Depth 960×576 10Hz와 NX D-FINE Nano 640 동시 실행으로 측정했다. 모든 비교 회차에서 원래 wheel/HV 30/30ms, 물리 10ms, staging reserve 2ms, clock bridge 50ms, 독립 보호를 사용했다. [이전 원본 분석](m12-frame-authority.md)

**판정.** 같은 최종 실행물에서 마지막 Actual의 Central SDK 수신부터 NX 발행까지 p95가 0.678ms에서 0.400ms와 0.421ms로 줄었다. 조기 발행 곡선 두 회차 중 한 회차는 30.200초 정속과 정상 종료를 달성했고, 한 회차는 30ms HV 입력 계약에 따라 보호로 전환했다. 대조군도 30.170초 정속을 달성했다. UE admission 여유의 p05는 대조군 2.164ms, 조기 발행 2.111ms와 1.995ms였다. 발행 단계의 단축은 관측됐으나 전 구간 여유의 증가나 반복 인수는 입증되지 않았다. 조기 발행은 명시적 선택 옵션으로 두고 R3는 미충족으로 유지한다.

## NX 여유가 1ms 아래로 내려간 경로

B1의 물리 프레임 1155에서 Outputs 16156은 같은 상위 명령 431에서 배분된 조향·제동·구동 명령 863 세 개의 Actual을 처음 모두 담았다. 원래 상위 생성 시각은 NX 341588228782139ns, 세 명령의 배타적 만료는 341588258782140ns였다. 12ms를 확보하려면 생성 후 18ms 안에 발행해야 했다. 실제 발행은 17.463ms 뒤였고 0.537ms가 남았다.

| B1의 원본 사건 | 상위 생성 후 ms |
|---|---:|
| Central 배분 슬롯 도래 | 7.984 |
| 새 grant 발행 기록 / 수신 확인 후 wheel 대기 진입 | 8.995 / 9.995 |
| 새 wheel로 준비 완료 / 배분 | 14.793 / 14.795 |
| Front 발송 / Zone 수신 | 14.803 / 15.382 |
| Steering / Brake Leaf가 원본 명령 수용 | 15.553 / 15.506 |
| Front 결과를 Central이 수용 / Rear 발송 | 16.197 / 16.197 |
| Rear Zone 수신 / Drive Leaf 수용 | 16.762 / 16.891 |
| 마지막 Actual의 Zone 송신 / Central SDK 큐 수신 | 17.179 / 17.389 |
| NX Outputs wire 기록 | 17.463 |

배분 전 4.798ms는 준비 사유 5(새 wheel 대기)에서 0(준비 완료)까지다. 직전 wheel은 대기 진입 시 이미 13.6ms가 지났고, 1154번 물리에서 취득한 새 wheel(상위 생성 후 9.930ms)을 담은 첫 입력을 NX가 13.822ms에 받았다. Drive 서비스가 이 wheel을 처음 기록한 시각은 14.070ms였다. Front 결과가 수용돼야 Rear로 보낼 수 있고, 세 Leaf의 원본 명령과 대응하는 Actual이 있어야 한 배치가 완성된다. 이 인과 순서와 wheel 입력의 시각을 보존했다. 첫 배치 864개 중 NX 여유가 0 이상 1ms 미만이었던 것은 16156 한 개였다. 같은 배치를 되풀이한 발행에서는 같은 구간이 1,437번이었다. 반복 발행 시 원래 만료시각은 그대로다. [Central 준비·배분 코드](../central/coordinator/async_coordinator_port.cpp)

수정한 대기는 **새 Actual 세 개가 도착한 뒤 다음 Outputs 발행 주기까지**다. 기존 NX Plant는 이미 실행 기회가 있어도 500µs 발행 타이머를 기다렸다. 조기 발행을 켜면 기존 Plant 실행에서 Central이 수용한 세 Actual의 원인 명령 번호를 확인하고, service·credit·release 마스크와 원래 권한 패킷을 갖춘 새 정상 배치를 한 번 먼저 보낸다. 주기 발행은 기존 일정대로 부분 전환과 보호까지 전달한다. UE는 두 검사에서 같은 원본 패킷과 만료시각을 사용한다. [NX 발행 코드](../tests/integration/someip/carla_plant.cpp) · [UE 검사 코드](../tools/carla/m7_nodrive/M7NoDrivePort.cpp)

## UE가 처음 거부한 지점

여유는 배타적 원래 만료에서 ‘판정 시각 + 10ms 물리 + 2ms reserve’의 상한과 1ns를 뺀 값이다. NX에서는 현지 단조시계, Host/UE에서는 그 시점에 유효한 clock 인증 상한을 썼다. ingress의 여유는 수신 시점에서 미리 계산한 12ms 값이다. 실제 ingress는 현재 패킷을 수용할 수 있고, 물리 release가 도래하면 preview가 12ms를 검사한다.

| 회차 · 물리 프레임 · Outputs | NX 발행 | Host wire | UE ingress | 첫 preview | staging 재검사 |
|---|---:|---:|---:|---:|---|
| B1 · 1155 · 16156 | +0.537 | −0.144 | −0.262 | −0.300 | 호출 전 거부 |
| E2 · 997 · 13756 | +3.203 | −0.552 | −0.575 | −0.581 | 호출 전 거부 |

B1은 ingress에서 패킷을 수용했고 37µs 뒤 첫 preview가 `native_command_interval_or_causal`을 반환했다. 그때 관측 자체의 4ms 신선도 여유는 +3.156ms였고, 같은 시점의 순간 패킷 관계도 유효했다. 인증된 NX 송신→Host wire 경과는 0.103–0.666ms였다. E2도 첫 preview에서 같은 사유로 거부됐다. 이 회차는 발행 후 Host wire까지 이미 3.051–3.741ms가 걸렸다. 판정 시각과 후보를 분리해 기록한 덕분에 두 사례 모두 staging 재검사까지 진입하지 않은 것을 확인했다. 과거 curve201의 57759에는 이 계측이 없다.

정상 적용도 같은 방식으로 대조했다. B2의 프레임 294·후보 1619는 원래 만료 342105551610183ns에 대해 ingress +2.583ms, preview +2.578ms, staging +2.529ms로 실제 적용됐다. E3의 프레임 855·후보 11477도 같은 원래 만료 342430138304717ns로 세 검사를 통과했다(+3.975/+3.908/+3.516ms).

각 물리 receipt에 실제 검사 단계, NX 관측 시각, 최초·최종 검사 시각, 호출 수, 사용한 clock 세대와 원래 거부 사유를 남긴다. 분석기는 양단 wire 전체 바이트, ingress 원본 Actual·permission, 적용 시 전체 패킷·원래 만료, 같은 프레임에서 성공한 preview 뒤의 staging을 대조한다. 한 프레임의 계측 용량을 넘기거나 근거가 빠지면 분석을 중단한다. Runtime은 매 Outputs의 Host 공유 쓰기 세부 기록을 생략하므로 Host 열은 wire 기록 시각이다. [대조 코드](m12_2r/command_supply.py)

## 수정 전후의 곡선 실측

비교 순서는 개발 실행물 B1(끔) → E1·E2(켬), 최종 실행물 B2(끔) → E3·E4(켬)이다. 최종 실행물은 즉시 발행 전에 세 원래 명령, permission과 마스크를 확인한다. E2의 측정 끝부분에는 NX에서 최종 소스 한 파일을 컴파일한 시간이 겹쳤다. E2의 wire 지연을 네트워크 또는 특정 스레드에 단독 귀속할 수 없다. 최초 준비 회차 `m124-hs-curve-auth0-ai`는 정상 0프레임, 영상 403/490이어서 표에서 제외하고 원본을 보존했다. 이후 영상 수신기의 외부 프로세스 수명을 늘려 준비 시간을 확보했다. 이 제한은 명령이나 물리의 제한 시간과 별개다.

모든 회차가 각 490개 영상 쌍을 물리 프레임과 대조했다. 정상 주행은 첫 정상 적용부터 마지막 연속 정상 물리 취득 종료까지의 벽시계 시간이다. 정속은 Runtime의 목표 속도 대역 지속 시간이다.

| 회차 | 정상 프레임 | 연속 정상 s | 정속 s | 정상 중 소비한 영상 쌍 | 보호 프레임 | 만료 정상 적용 | Runtime |
|---|---:|---:|---:|---:|---:|---:|---|
| B1 | 863 | 8.625 | 5.580 | 86/86 | 3,955 | 0 | FAIL |
| E1 | 3,429 | 34.281 | 30.180 | 343/343 | 0 | 0 | PASS |
| E2 | 691 | 6.901 | 3.860 | 69/69 | 4,127 | 0 | FAIL |
| B2 | 3,430 | 34.291 | 30.170 | 343/343 | 0 | 0 | PASS |
| E3 | 562 | 5.626 | 2.580 | 56/56 | 4,256 | 0 | FAIL |
| E4 | 3,432 | 34.311 | 30.200 | 343/343 | 0 | 0 | PASS |

같은 회차에서 측정한 값이며 단위는 ms다. 최초 배치 발행의 분포와 실제 적용한 정상 프레임의 분포는 표본이 다르다. 각 구간의 분위수는 더해서 전체 지연을 구할 수 없다.

| 회차 | 상위 생성→배분 p50/p95 | 배분→첫 Outputs p50/p95 | 마지막 Actual 중앙 SDK 수신→Outputs p50/p95 | 첫 발행 NX 여유 최소/p50 | UE admission 여유 p05/p50 | preview→staging p50/p95 |
|---|---:|---:|---:|---:|---:|---:|
| B1 | 0.807 / 10.215 | 2.641 / 3.443 | 0.355 / 0.645 | 0.537 / 5.730 | 1.975 / 2.587 | 0.067 / 0.093 |
| E1 | 1.211 / 10.403 | 2.453 / 3.470 | 0.157 / 0.263 | 2.107 / 5.939 | 2.011 / 2.902 | 0.067 / 0.090 |
| E2 | 0.807 / 10.211 | 2.767 / 3.581 | 0.345 / 0.393 | 2.990 / 5.802 | 2.079 / 2.881 | 0.063 / 0.077 |
| B2 | 1.212 / 10.022 | 2.700 / 3.907 | 0.462 / 0.678 | 2.682 / 5.698 | 2.164 / 2.895 | 0.070 / 0.092 |
| E3 | 1.780 / 10.013 | 2.606 / 3.159 | 0.298 / 0.400 | 0.212 / 5.827 | 2.111 / 2.567 | 0.062 / 0.077 |
| E4 | 1.404 / 10.417 | 2.623 / 3.632 | 0.251 / 0.421 | 2.571 / 5.572 | 1.995 / 2.758 | 0.067 / 0.087 |

같은 최종 실행물의 대조군(B2)과 조기 발행 반복(E3·E4)에서 Leaf별 경로를 비교했다. 중앙값, ms다. Actual의 송신 시각은 P05의 물리 취득 시각과 구별해 원래 패킷 길이·CRC와 일치하는 Zone SDK 송신 호출을 사용했다.

| Leaf · 회차 | 배분→발송 | 발송→Zone 수신 | Zone→Leaf 수용 | Leaf→Zone Actual 송신 | Zone Actual→Central SDK 수신 |
|---|---:|---:|---:|---:|---:|
| front-1-steering · B2 | 0.005 | 0.558 | 0.191 | 1.246 | 0.231 |
| front-1-steering · E3 | 0.005 | 0.452 | 0.181 | 1.071 | 0.251 |
| front-1-steering · E4 | 0.005 | 0.493 | 0.109 | 1.324 | 0.325 |
| front-1-brake · B2 | 0.005 | 0.558 | 0.244 | 1.037 | 0.240 |
| front-1-brake · E3 | 0.005 | 0.452 | 0.120 | 1.331 | 0.282 |
| front-1-brake · E4 | 0.005 | 0.493 | 0.131 | 1.109 | 0.311 |
| rear-1-drive · B2 | 0.997 | 0.386 | 0.170 | 0.265 | 0.233 |
| rear-1-drive · E3 | 1.167 | 0.425 | 0.119 | 0.319 | 0.191 |
| rear-1-drive · E4 | 1.149 | 0.392 | 0.148 | 0.289 | 0.219 |

## 독립 보호와 회귀

E3의 첫 보호 프레임은 856이었다. 직전 정상 프레임 855의 staging은 3.516ms 여유로 성공했다. NX Outputs 11482 다음의 11483에서 service/credit 마스크가 255에서 239로 바뀌며 Drive 비트가 내려갔다. Host는 6µs 뒤 첫 경계에 `NX_authority`를 기록했다. Drive의 최초 로컬 고장은 `LocalInputsUnavailable`이었다. 당시 wheel과 HV source의 나이는 14.993ms였고 HV 의존 원본은 30.139ms였다. 이 회차에는 UE의 정상 후보 거부가 없었다. 수정 활성 상태에서도 첫 배치 11467의 NX 여유가 0.212ms인 사례가 있었다. 상위 생성부터 배분까지 15.998ms, 그중 새 wheel 대기 6.015ms가 소요됐다.

800프레임 직선 wheel 입력 상실은 기존 R4 원본과 같은 프로파일로 최종 NX 조기 발행을 켜고 따로 시험했다. 아래 시간은 주행 중 입력 상실 시각부터의 실측이며 단위는 ms다.

| 회차 | 권한 회수·보호 선택 | 첫 바퀴 토크 0 | 토크 0에서 첫 1MPa | 첫 정차 | 정차거리 |
|---|---:|---:|---:|---:|---:|
| 기존 wheel | 23.143 | 23.937 | 227.896 | 638.447 | 0.02817m |
| 최종 auth-wheel | 23.113 | 23.761 | 227.714 | 638.265 | 0.02815m |

두 회차 모두 독립 보호 latch, 정차 유지, 접촉기 개방, HV-off와 matching EndAck를 확인했다. 최신 로컬 빌드의 native 1,720/1,720, M4 17/17, wire 4/4, bounded clock 8/8, WAL 장애·복구 6/6이 통과했다. 과거 실패 항목 `M4AsyncRuntime.TransportTraceCorrelatesOriginalAuthorityWithoutChangingPhysicalResponse`도 이번 빌드에서는 통과했다. 과거 시험의 판정은 각 원본에 보존했다.

## 실행물, 원본 및 재현

원본 루트는 `/e/stratadrive-m12-4`다. 표의 회차는 `m124-hs-curve-auth-{b1,e1,e2,b2,e3,e4}`, 보호 시험은 `m124-hs-hvoff-straight-{wheel,auth-wheel}`이다. 각 디렉터리에 양단 wire, UE spool 링크, clock, Zone·Leaf·Central 기록, 보호 판정, 영상 전달, 종료 판정이 있다. 형제 파일 `.env`, `.install`, `.restore`, `.nx-sha256`, `.host-sha256`은 실행 당시의 값이다. 감사 JSON과 프레임별 JSONL은 `authority-1300242d/report`, 빌드·회귀 로그와 실행 스크립트는 `authority-1300242d`에 있다. 회차별 자료 해시와 모든 Leaf의 구간별 표본 수·분위수는 [실측 JSON](m12-command-supply.json)에 있다.

| 실행물 | SHA-256 |
|---|---|
| NX 개발 | `c026af85efc9c9dfdd2575dd730fa6ad8da53665882aba58e38817d082cdc29a` |
| NX 최종 | `7b91d33c3f0c1e8c310d3fa426ad310807c1e239fb692dd523d34489571580c7` |
| Host Plant | `1b459d958a67dc32b13043b5e5a2fd9f0c6f8da62d311cb2e3adc6a2612d8692` |
| UE 계측 모듈 | `ad3a850c99b2be38388234ef068b64aa1e268b26bc6ffe3eff0c2e63170e3cf0` |
| 시험 후 복원한 UE 모듈 | `099f15274e768049c774166b17eb55838e672f9098f7d9e9f89aeddab6f81134` |
| 동시 실행 D-FINE Nano | `ae8e94afe206a7323a9472a4d0be2fe4adf4b3c70e04d99d5dd3bab286c2a863` |

전용 시험 장비에서 아래 명령은 봉인한 최종 실행물과 같은 카메라·수신기·기록 프로파일을 사용한다. 회차 이름은 Host와 NX 양쪽에 없는 새 이름이어야 한다. 첫 인자는 새 회차 이름, 둘째는 조기 발행(0/1)이다. 독립 보호 시험은 같은 실행물로 wheel 상실을 선택한다. 분석은 물리 실행이 끝난 원본을 읽는다.

```bash
q=/e/stratadrive-m12-4/authority-1300242d
bash "$q/trial" repeat-baseline-01 0
bash "$q/trial" repeat-eager-01 1
STRATADRIVE_M12_SENSOR_LOSS=wheel STRATADRIVE_M12_GATE_TRACE=1 \
  STRATADRIVE_M12_SUPPLY_TIMING=1 STRATADRIVE_M12_EAGER_OUTPUTS=1 \
  bash "$q/run-power" runtime straight repeat-wheel-01

out=$(mktemp -d)
python3 deploy/m12_2r/command_supply.py /e/stratadrive-m12-4/m124-hs-curve-auth-e4 \
  "$out/e4-gates.jsonl" > "$out/e4.json"
```

일반 실행 진입점은 `deploy/m12_2r/run_integrated.sh`다. UE 계측은 `STRATADRIVE_M12_GATE_TRACE=1`, NX 조기 발행은 `STRATADRIVE_M12_EAGER_OUTPUTS=1`로 선택한다. UE 빌드는 `tools/carla/m7_nodrive/build_endurance.py --wall-camera`와 기존 엔진·소스·출력 인자를 사용한다. NX는 기준 소스의 기존 Release 오브젝트에 변경된 `carla_plant.cpp`를 재컴파일해 같은 라이브러리로 링크했다. `nx-final-build.log`에 컴파일·링크 인자와 최종 해시가 있다.

후속 실측에서는 조기 Outputs를 끈 동일한 실행물로 Controller release와 배분 슬롯의 위상을 비교했다. 두 wheel 대기 사례의 원래 만료와 회차별 NX·UE 여유는 [Central 배분 위상 보고서](m12-central-allocation-phase.md)에 있다.
