# M12 저속 CARLA 통합 시간 예산

기준은 `30ec2e3f`다. 0.5m/s 주행에서 새 관측은 도착하는 대로 처리하고, 다음 입력이 늦을 때 마지막 정상 명령과 원천이 물리 구간을 끝까지 덮는지 확인했다. 직전 30ms 기준 곡선에서는 가장 이른 UE 거부 후보가 7.557ms 부족했다. HV dependency만 50ms로 둔 곡선에서는 최초 보호 프레임의 UE proof 나이가 최대 4.083ms였다. [이전 회차 원본 분석](m12-drive-sensor-handoff.md)

| 시험 항목 | 기준 | 최종 시험 후보 |
|---|---:|---:|
| Controller와 배분의 명목 주기 | 10ms | 10ms |
| 정상 명령의 슬롯 기준 상한, Zone 상태, Actual, Wheel·pose, Drive HV 표본의 원천 나이 | 30ms | 50ms |
| Drive HV 계산에 사용된 원천 나이 | 30ms | 70ms |
| NX가 조립한 증명의 UE 허용 나이 | 4ms | 8ms |
| 다음 물리 구간 + staging reserve | 10 + 2ms | 10 + 2ms |
| 독립 감시 실행 기회 / 마감 | 2 / 4ms | 2 / 4ms |

Controller는 원래 슬롯의 50ms 상한과 실제 Wheel 원천의 60ms 모델 상한 중 먼저 끝나는 시각을 발행한다. 각 하위 명령은 부모 명령, 실제 grant, Actual 및 전원 입력이 허용한 시각 중 가장 이른 시각에서 끝난다. NX와 Host는 수신 시각으로 원천을 갱신하지 않는다. BMS의 원래 50/70ms와 세션 credit 60ms, Wheel/HV skew 20ms, 시계 불확실성 4ms 상한을 사용한다. UE 로컬 보호 제동은 4ms 이내 표본과 30ms 원천 상한을 사용한다. ECU 감시, 보호 전환, 정상 정차·접촉기 개방·EndAck의 기존 판정으로 각 시험을 평가했다.

## 실측

정상 시간은 최초 정상 적용부터 마지막 정상 물리 취득까지다. 정속 시간은 목표 속도 ±0.05m/s의 연속 구간이다. NX와 UE 여유는 10ms 물리와 2ms reserve를 확보한 뒤 남은 시간의 하위 5% 값이다. NX는 각 새 명령 묶음의 첫 발행, UE는 실제 정상 프레임의 staging을 기준으로 한다. 마지막 열은 같은 프레임에서 원래 상위 명령 생성부터 실제 적용까지의 보수적 경과시간 p95다. 320 solver, 기본 위상, 조기 Outputs 비활성, deferred GPU readback, Controller 100Hz, 동일 late-input 정책을 사용했다. 영상 회차는 카메라·AI shadow를 함께 실행했다. [회차별 수치와 원본 판정 해시](m12-joint-timing.json)

| 조건과 회차 | 정상 / 정속 (s) | 생성→배분 p95 (ms) | NX 여유 p05 (ms) | UE 여유 p05 (ms) | 생성→실제 적용 p95 (ms) |
|---|---:|---:|---:|---:|---:|
| 영상 곡선 · 30ms 기준 | 11.775 / 8.721 | 0.408 | 5.276 | 2.838 | 6.305 |
| 영상 곡선 · 기존 HV dependency만 50ms | 34.012 / 30.180 | 0.625 | 4.706 | 2.552 | 6.137 |
| 영상 곡선 · joint50, UE 최종 상한 수정 전 | 34.291 / 30.180 | — | — | 8.378 | 5.996 |
| 영상 곡선 · joint50, UE 최종 상한 수정 후 | 5.351 / 2.297 | 0.608 | 13.950 | 11.029 | 6.231 |
| 영상 곡선 · joint50-hv70 | 34.291 / 30.180 | 0.424 | 13.482 | 11.039 | 5.926 |
| 영상 직선 · joint50-hv70 | 5.914 / 2.859 | — | — | — | 6.305 |
| 비영상 직선 · joint50-hv70 | 34.291 / 30.180 | 0.224 | 13.618 | 11.001 | 6.081 |

중간 회차 `rjoint01`은 정상 물리 프레임 3,430개 중 3,406개에서 UE 최종 staging이 Actual/Wheel 원천을 30ms로 다시 제한했다. 바이트 단위로 일치한 원래 패킷과 실제 UE의 최종 만료 시각을 대조해 측정했다. 정상 정차 유지 중 frame 3739에서 `normal_stop_original_selection` 거부 후 보호로 전환됐다. 이 회차는 최종 후보의 반복 횟수에서 제외했다.

`rjoint02`에서는 최종 staging의 정상 Actual 상한도 50ms로 일치시켰다. frame 818에서 UE의 첫 실행 기회가 예정 시각보다 24.648ms 늦었다. 후보 10648은 ingress와 preview를 통과했고 staging에도 3.305ms의 명령 여유가 있었다. Drive가 갖고 있던 Wheel/HV 표본은 33.115ms, 그 HV를 계산한 원천은 50.064ms였다. Drive의 독립 보호가 작동했고 UE가 `wall_normal_closed`로 적용을 거부했다. 이후 첫 Drive 갱신 기록까지 기존 HV dependency 나이는 60.670ms에 도달했다. 이 경계를 근거로 다음 시험에서 HV dependency에 70ms를 배정했다. 같은 보호 이후 생성된 관측만으로 이 프레임의 반사실적 주행 성공을 판정할 수는 없다.

`rjoint03`은 정상 정차 요청 후 1.132초에 물리 정지, 1.876초에 NormalStop 완료를 기록했다. 4,900개 물리 프레임, 1,389개 정차 유지 프레임, RGB·Depth/AI shadow 490쌍, 권한 만료 적용 0건, 마지막 프레임의 정산·EndAck를 확인했다. 실제 Wheel 원천→적용 p95는 30ms 기준 9.715ms, 이 회차 9.698ms였다. 생성→적용의 측정 코드는 원본 증명의 부모 source와 UE가 기록한 적용 시각의 시계 상한을 사용한다. [비교 측정 코드](m12_2r/applied_source_age.py)

## 영상 직선의 첫 거부

`rjoint05`의 마지막 정상 프레임은 872였다. 해당 프레임의 물리 처리 후 다음 UE 수신 처리까지 38.394ms가 흘렀다. 이 중 35.900ms를 UE의 프레임 종료 동기화 호출 `FFrameEndSync::Sync()`에서 보냈고, 호출 중 게임 스레드가 CPU를 쓴 시간은 1.175ms였다. 프레임 873의 첫 실행은 예정 시각보다 35.113ms 늦었다. 어떤 렌더 작업이 동기화 복귀를 지연시켰는지는 이 측정으로 특정할 수 없다.

UE가 변경된 Actual을 처리한 두 시점 사이에 46.385ms가 흘렀다. 그 사이 NX의 Outputs와 Host의 원본 수신 로그에서 양 끝을 포함한 78개 패킷이 바이트 단위로 일치했다. NX의 조향·제동·구동 카운터는 순서대로 진행했다. UE에서는 이전 값 `135/135/31` 다음에 `146/146/43`이 보였다. 증가량 `11/11/12`가 수신 허용치 10을 초과했고 첫 거부 사유는 `native_ingress_actual_receiver`였다. 마지막 후보 11625는 증명 나이 한도까지 6.494ms가 남았지만, 같은 수신 시각에 물리 10ms와 reserve 2ms를 대입하면 Wheel·명령의 만료까지 3.790ms가 부족했다. 기존 실제 피드백의 순서를 보존하는 것과 다음 물리 실행 기회를 확보하는 것이 모두 필요하다.

이 회차는 카메라·AI 490쌍을 수집했고 독립 제동 4,228프레임과 만료 정상 적용 0건을 남겼다. Host의 wire 기록 큐가 가득 차 `native-first-boundary.csv`가 생성되지 않았고 전체 기록·종료 판정은 실패했다. 최초 UE 거부는 실제 receipt에서 확인했다. Host의 최초 보호 사유와 UE 거부의 선후는 미확정이다. 표의 빈 칸은 원본 간 대조를 마치지 못한 집계다. 중간 회차 `rjoint01`의 UE 여유만 당시 바이너리가 실제 저장한 최종 만료 시각으로 따로 계산했다.

비영상·AI 미실행 직선 `rjoint06-null`은 같은 프로파일로 4,900프레임, 정속 30.180초, 정상 정차 1.857초, 정차 유지 1,388프레임과 종료를 통과했다. 만료 정상 적용과 독립 제동은 모두 0건이었다. 최종 후보의 영상 인수 관측은 곡선 1/1, 직선 0/1이다. 첫 실패에서 반복 시험을 종료했으며 직선·곡선 각 3/3 및 300초 내구는 미확인이다.

## 원천 단절과 보호

`rjoint04-coilloss`는 영상 직선에서 주행 중 coil 피드백의 갱신을 동결했다. 0.1764m/s에서 주입 후 62.945ms에 권한을 닫고 보호를 선택했고, 63.867ms에 실제 바퀴 토크가 0, 268.497ms에 제동압이 1MPa에 도달했다. 689.467ms에 정지했고 측정 거리는 3.726cm였다. 물리 응답, HV off, 최종 접촉기 개방, EndAck가 모두 고장 시험 판정을 통과했다. 정상 운행을 기대하는 NX fixture의 원시 종료 코드는 1이며 CARLA와 Host Plant 종료 코드는 0이다.

기존 30/50ms HV dependency 시험에서 비슷한 주입 속도의 coil 단절 검출은 각각 23.74/43.94ms, 정지거리는 2.86/3.34cm였다. 70ms 후보는 정상 주행 중 명령 생성→적용 지연을 늘리지 않았지만 이 고장의 검출은 30ms 기준보다 약 39ms 늦었다. 각 조건 한 번의 저속 CARLA 측정이다. [기존 보호 실측](m12-4-contract-qualification.md)

## 통합 판단과 회귀

저속 통합 시험은 정상 50ms, Drive HV dependency 70ms, UE 증명 8ms를 다음 비교 기준으로 삼는다. 기본 운행 프로파일 승격은 보류한다. 영상 직선의 다음 변경 대상은 게임 스레드가 렌더를 기다리는 동안에도 Host에 도착한 Actual을 순서대로 검증하는 경로와, 다음 물리 구간의 제때 실행이다. 적용 시점에는 해당 프레임에 사용할 최신 검증값의 원래 만료를 검사한다. 같은 영상 직선에서 수신 카운터, 만료 여유, Host 최초 보호 기록 및 정상 종료가 함께 확인돼야 반복 인수를 재개할 수 있다.

원래 프로파일의 관련 구성요소 시험은 19/19, 두 후보의 원천·HV·증명 경계 집중 시험은 각각 8/8, 최종 후보의 생성 주기·만료 재생 시험은 5/5였다. 기존 19개 시험을 그대로 각 후보에 적용한 결과는 16/19였다. `CoupledFiveMsPlantProgressWithoutRelaxingNativeBudgets`는 30ms 원천 상한과 10ms 모드의 정상 적용 0회를 기대한다. `StructuredPreviewKeepsOriginalIntervalAndExpiry`와 `RecoveryPreviewKeepsOriginalGateAfterStaging`은 더 짧은 reserve에서만 통과하는 횟수의 하한을 기대한다. 후보에서 그 횟수는 모두 0이었다. 기존 기대값과 이 실패 기록을 보존했다.

## 재현

기존 30ms 기본 빌드와 별도로 생성한 저속 CARLA 한정 시험 소스를 제공한다. 다음 명령은 새 디렉터리에 고정 커밋의 소스와 시험 변경을 전개한다. 기존 CARLA 엔진 오브젝트와 M10 빌드 증적, Host와 NX의 M12 의존성은 통합 시험 환경의 것을 사용한다.

```bash
deploy/m12_2r/profiles/prepare_joint_timing.sh joint50-hv70 /tmp/stratadrive-joint50-hv70
```

생성한 소스에서 NX의 `someip_front_adapter`, Host의 `m12_remote_wall_plant`를 빌드한다. UE는 같은 소스의 `tools/carla/m7_nodrive/build_endurance.py`에 `--wall-camera --wall-engine-timing`을 지정해 빌드한다. 50ms 비교 소스는 같은 준비 스크립트의 `joint50` 인자로 생성한다. [준비 스크립트](m12_2r/profiles/prepare_joint_timing.sh)

기존 Host–NX 실행 환경에서 `M12_REMOTE_PLANT`와 `STRATADRIVE_M12_NX_SOURCE`, `STRATADRIVE_M12_NX_BUILD`를 후보 빌드로 지정하고 해당 UE 모듈을 설치한다. 다음은 생성한 소스의 `deploy/m12_2r/run_integrated.sh`를 실행한 주요 조건이다. 영상 실행은 기존 shadow 수신기와 `STRATADRIVE_M12_SHADOW_CONFIG`를 사용한다. 런처의 표준 인자는 SSH 별칭, NX 프로젝트, 새 Host 결과 디렉터리, 새 회차 이름이다.

```bash
export STRATADRIVE_M12_HV_PROFILE=m12-wall10-joint50-hv70-v1
export STRATADRIVE_M12_CONTROLLER_HZ=100 STRATADRIVE_M12_CONTROLLER_INPUT_WAIT=2
export STRATADRIVE_BOUNDED_CLOCK=1 STRATADRIVE_CARLA_STREAM=1 STRATADRIVE_TARGET_MPS=0.5
export STRATADRIVE_WALL_TICKS=4900 STRATADRIVE_PLATEAU_MS=30000 STRATADRIVE_M12_ROUTE=straight
export STRATADRIVE_M12_EAGER_OUTPUTS=0 STRATADRIVE_M12_WHEEL_PHASE=0 STRATADRIVE_M12_CAMERA_READBACK=deferred
export STRATADRIVE_M12_RECORDING=runtime STRATADRIVE_M12_SUPPLY_TIMING=1 STRATADRIVE_M12_GATE_TRACE=1
```

원본의 후보별 공급 여유는 각 빌드 소스의 `deploy/m12_2r/command_supply.py RUN NEW_GATE_JSONL`, 실제 적용 지연은 프로젝트의 `python3 deploy/m12_2r/applied_source_age.py RUN`으로 재생한다.

실행 원본은 `/e/stratadrive-m12-4/m124-hs-{curve,straight}-receipt-rjoint*`, 각 빌드·실행 wrapper·수신 로그·후보별 여유는 같은 디스크의 `timing-30ec2e3f`에 있다. 최종 UE 모듈 SHA256은 `b7d406f9ebb22a0c9c737871a4717b4d21646e985be7546a9f89171ce003779e`다.

같은 시간 계약에서 렌더 대기 중 Actual을 순서대로 검증한 후속 시험은 별도로 기록했다. [UE 순차 수신과 신호별 실측 여유](m12-ordered-feedback.md)
