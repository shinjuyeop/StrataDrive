# UE 물리 취득과 100Hz Controller 슬롯

기준은 `07add138`이다. Town04_Opt 0.5m/s 곡선, RGB·Depth 960×576@10Hz, D-FINE Nano shadow, 동일 슬롯 입력 재확인, deferred GPU readback과 조기 Outputs 비활성을 사용했다. UE 물리 receipt의 실제 취득 시각을 원래 Plant Wire의 Wheel과 대조하고, NX의 Controller 예정 release 및 실제로 그 Wheel을 사용한 release에 연결했다. [이전 프레임 간 분석](m12-ue-interframe.md) · [원본 대조 코드](m12_2r/audit_physical_input.py)

| 보존 회차와 frame | BeforeTick → AfterTick | 게임 스레드 CPU | 취득 − 인접 Controller release | 실제로 사용한 release |
|---|---:|---:|---:|---|
| `rframe01` 3305, 성공 회차에서 가장 긴 정상 비교 구간 | 1.756ms | 1.633ms | −2.719ms | 해당 슬롯 |
| `rstate03` 1294, 보호 2프레임 전 | 3.910ms | 3.512ms | −0.148ms | 해당 슬롯 |
| `rstate03` 1295, 보호 직전 | 3.845ms | 3.463ms | +2.144ms | 10ms 뒤 슬롯 |
| `rframe02` 2182, 보호 직전 | 4.563ms | 3.976ms | +0.606ms | 10ms 뒤 슬롯 |
| `rphys01` 1254, 보호 직전 | 5.823ms | 5.713ms | +1.545ms | 10ms 뒤 슬롯 |
| `rphys02` 3050, 새 성공 회차의 가장 긴 정상 구간 | 3.305ms | 3.191ms | −0.048ms | 해당 슬롯 |
| `rphys04` 771, 보호 직전 | 3.880ms | 3.590ms | +0.064ms | 10ms 뒤 슬롯 |

표의 인접 release는 취득 시각과 가장 가까운 예정 슬롯이다. 명령을 생성한 슬롯은 원래 Wheel source와 Controller 이벤트로 확인했다. 첫 성공 회차의 3,303개 연결된 정상 프레임에 3ms 이상 구간이 없었다. `rstate03` frame 1294는 3.910ms가 걸렸어도 취득이 release 전에 끝났고 해당 슬롯에서 입력을 사용했다. 이 두 연속 프레임은 물리 구간 길이와 슬롯 위상을 함께 봐야 하는 이유를 보여준다. [기존 입력 재확인 규칙](m12-controller-input-wait.md)

## 실제 UE 호출과 첫 거부

기존 Linux preload에 `FPhysScene_PhysX::StartFrame`, `FPhysScene_PhysX::EndFrame`, `UWorld::EnsureCollisionTreeIsBuilt`, `UEngine::ConditionalCollectGarbage`, `IncrementalPurgeGarbage`의 입구와 복귀를 추가했다. 기록은 game thread에서 같은 Host 단조시계로 남긴다. 배포된 UE 라이브러리의 동적 호출을 사용하며 기록기는 각 호출의 원래 인수와 `errno`를 보존한다. 오프라인 분석기는 중첩 호출과 기존 v1 동기화 파일을 처리한다. [계측 코드](../tools/carla/m7_nodrive/frame_sync_timing.cpp) · [프레임 분석기](m12_2r/audit_host_supply.py)

| `rphys01` 구간 | 직전 정상 frame 1253 | 마지막 정상 frame 1254 |
|---|---:|---:|
| `BeforeTick` → PhysX `StartFrame` 진입 | 0.301ms | 0.414ms |
| PhysX `StartFrame` 호출 | 0.011ms | 0.030ms |
| PhysX `StartFrame` 복귀 → `EndFrame` 진입 | 0.428ms | 2.885ms |
| PhysX `EndFrame` 호출 | 0.003ms | 0.003ms |
| PhysX `EndFrame` 복귀 → `AfterTick` | 0.165ms | 2.490ms |
| 명령 적용 → `AfterTick` | 0.903ms | 5.813ms |

Frame 1254의 구간 시작과 끝에서 게임 스레드 CPU는 모두 10이었고, 비자발적 문맥 전환과 페이지 fault는 0건이었다. 두 충돌 트리 호출의 합은 0.006ms, receipt 완료 뒤 같은 프레임의 `FFrameEndSync::Sync()`는 0.005ms였다. `ConditionalCollectGarbage`와 `IncrementalPurgeGarbage` 기록은 이 물리 구간 밖에 있었다. 두 긴 구간은 tick group 실행, task 처리 및 물리 연동을 포함한다. 호출 경계만으로 개별 함수의 비용은 판정할 수 없다.

새 Wheel을 얻었을 때는 Controller의 예정 슬롯을 이미 1.545ms 지났다. Central은 그 Wheel과 이전 Controller root를 배분에 사용했다. 다음 frame 1255의 Outputs 17827은 NX 발행 여유 +0.707ms, Host ingress +0.049ms, UE preview +0.045ms였다. Staging에서 −0.008ms가 되어 처음 실패했다. 이 후보의 원래 expiry는 세 Leaf의 command 및 이전 Controller root가 제한했다. Frame 1255에서 `CARLA_server_trip` 보호가 기록됐다. [명령 공급 분석기](m12_2r/command_supply.py)

`rphys02` frame 3050은 PhysX `StartFrame` 이전에 2.628ms를 썼다. `StartFrame` 복귀→`EndFrame` 진입은 0.480ms, `EndFrame` 복귀→`AfterTick`은 0.182ms였다. 새 Wheel이 예정 release 48.485µs 전에 취득돼 같은 슬롯에서 사용됐다. 별도 CPU 샘플에서 이 물리 시작 전 구간의 세 실행 주소가 PropertyAccess, Engine, CoreUObject에 걸쳐 있었다. 샘플로 각 함수의 전체 실행 시간은 계산하지 않았다.

## 실제 차량 solver 호출을 확인한 회차

`rphys04`에서는 `PxVehicleUpdates`와 `UWorld::FlushLevelStreaming`도 계측했다. 실제 PhysXVehicles 모듈은 UE에서 `RTLD_LOCAL`로 열었다. `rphys03` 준비 회차의 `RTLD_NEXT` 조회 실패를 직접 호출한 모듈의 로드 핸들로 해결했다. 준비 회차는 수용 집계에서 제외했고 그 회차의 수신기를 정리한 뒤 새 이름으로 실행했다.

| `rphys04` 구간 | 직전 정상 frame 770 | 마지막 정상 frame 771 | 첫 보호 frame 772 |
|---|---:|---:|---:|
| `BeforeTick` → PhysX `StartFrame` 진입 | 0.321ms | 0.971ms | 0.902ms |
| PhysX `StartFrame` 복귀 → `EndFrame` 진입 | 0.501ms | 2.146ms | 2.149ms |
| 그 안의 `PxVehicleUpdates` 호출 | 0.293ms | 1.561ms | 1.467ms |
| PhysX `EndFrame` 복귀 → `AfterTick` | 0.165ms | 0.712ms | 0.706ms |
| receipt 완료 뒤 동일 프레임 `FFrameEndSync::Sync()` | 0.005ms | 0.019ms | 0.018ms |

4,900개 물리 receipt 모두에서 `PxVehicleUpdates`를 연결했다. Frame 771에서 이 호출은 자체 wall 1.561ms 중 게임 스레드 CPU 1.561ms를 썼다. 이전 프레임 대비 이 호출에서 추가된 1.268ms는 `BeforeTick`→`AfterTick` 전체 증가 2.878ms의 약 44%였다. 원래 Wheel은 예정 release를 63.733µs 넘겼고, 새 Controller root는 10ms 뒤 release에서 발행했다. 다음 frame 772의 Outputs 9748은 NX 발행 +0.744ms와 UE preview −0.277ms를 기록했다. `FlushLevelStreaming`, GC와 프레임 종료 fence의 기록으로 이 보호 직전의 물리 구간 증가를 설명할 수 없었다.

별도 CPU 샘플에서 Frame 771은 PhysX 시작 전 `FLockFreePointerListLIFOBase::PopAllAndChangeState`, 차량 업데이트 중 `physx::processSuspTireWheels`와 `UM7NoDriveMovement::GenerateTireForces`, PhysX 종료 뒤 `USceneComponent::GetAttachSocketName`을 실행했다. `/proc` 매핑과 실행 ELF segment의 가상 주소·파일 오프셋을 사용해 주소를 대응시켰다. 이 네 표본은 실행 위치를 보여주며 함수별 비용이나 여러 구간이 함께 느려진 원인은 판정할 수 없다.

## Runtime 검증

NX 여유는 각 complete batch의 최초 Outputs, UE 여유는 실제 적용된 정상 후보의 admission을 기준으로 한다. 표에는 각각 p50을 표시했다. 최초 거부 후보의 수치는 위에서 개별 기록으로 비교했다.

| 회차 | 정상 구간 | 정속 | NX 여유 p50 | UE 정상 admission 여유 p50 | 정상 종료 포함 인수 |
|---|---:|---:|---:|---:|---:|
| `rphys01` | 9.636s | 6.580s | +6.279ms | +2.913ms | 실패 |
| `rphys02` | 34.291s | 30.180s | +5.854ms | +3.004ms | 성공 |
| `rphys04` | 4.835s | 1.780s | +6.265ms | +3.080ms | 실패 |

세 회차 모두 4,900개 물리 receipt와 카메라·AI 490/490을 확보했고 만료 권한의 정상 적용은 0건이었다. 두 실패 회차에는 보호가 기록됐고 최종 종료 검증도 실패했다. 세 실측은 서로 다른 계측 구성을 사용했으므로 개선 효과의 A/B 자료로 사용할 수 없다. 기존 10ms 물리, 30/30ms 원천, 2ms reserve, 4ms watchdog, 320 solver와 보호 계약을 적용한 진단 결과다. 정상 종료를 포함한 30초 정속은 1/3회였다. Native 회귀 21/21, v1 호환, 게임 스레드 필터, 중첩 시간 기록, `RTLD_LOCAL` ABI 검사를 통과했다. 모든 실행 뒤 원본 UE 모듈의 SHA-256을 확인했다. [실측 JSON](m12-physical-input-timing.json)

## 재현

원본 root는 `/e/stratadrive-m12-4`다. `physical-tick-07add138`에 실행 wrapper, 실험 도구와 전체 감사 결과가 있다. `frame-sync.bin`은 Runtime의 `runtime/`에 생성된다. `STRATADRIVE_M12_STATE_PATH=1`, `STRATADRIVE_M12_INTERFRAME=1`과 `STRATADRIVE_M12_FRAME_SYNC_PROBE`로 같은 진단을 선택한다.

```bash
run=/e/stratadrive-m12-4/m124-hs-curve-receipt-rphys01
python3 deploy/m12_2r/audit_physical_input.py "$run" --frame 1253 --frame 1254 --frame 1255
python3 deploy/m12_2r/audit_host_supply.py "$run" --game-thread-only --frame 1254
```
