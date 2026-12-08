# UE receipt 완료부터 다음 PumpWall까지

기준은 `fe5f474c`다. 이전 0.5m/s 카메라·AI 곡선에서는 frame 1295의 receipt 완료→다음 `PumpWall` 사이에 **22.879ms**가 걸렸다. 게임 스레드 CPU 시간은 3.297ms였다. 이 구간이 실제 입력 취득과 NX의 원래 HV 의존성 만료 사이에 있었다. [이전 실측](m12-allocation-rejection.md)

이번 계측은 receipt 처리 완료, 월드 스냅샷 발행 완료, 센서 post-physics 처리 완료, CARLA post-tick 종료, UE end-frame·begin-frame 콜백, 다음 CARLA pre-tick과 첫 `PumpWall` 시각을 같은 Host 단조시계에 기록한다. 구간별 게임 스레드 CPU 시간과 문맥 전환 횟수도 보존한다. 각 행은 **구간을 시작한 receipt의 프레임 번호**에 속한다. `FFrameEndSync::Sync()`는 UE4 Linux 실행 파일의 동적 호출을 계측 라이브러리에서 감싸 호출 입구와 복귀를 별도로 기록한다. 따라서 호출 자체의 소요 시간과 CARLA post-tick→UE end-frame 콜백 전체의 시간을 대조할 수 있다. [CARLA 계측](../tools/carla/m7_nodrive/M7NoDrivePort.cpp) · [프레임 동기화 계측](../tools/carla/m7_nodrive/frame_sync_timing.cpp) · [분석기](m12_2r/audit_host_supply.py)

실측 설정은 Town04_Opt 0.5m/s 곡선, RGB·Depth 960×576@10Hz, D-FINE Nano shadow, Controller 100Hz와 동일 슬롯 입력 재확인, 조기 Outputs 비활성, deferred readback, 320 solver다. 계측은 UE authority 계산 경로와 독립된 선택 기능이다. 프레임 동기화 계측은 기존 호출을 실행하고, 전용 이진 파일에 고정 크기 기록만 남긴다.

## 실측에서 확인한 구간

- **첫 회차.** 34.291초 정상 주행, 30.180초 정속과 정상 종료를 달성했다. 정상 3,430프레임에서 각 프레임 구간을 해당 `FFrameEndSync::Sync()` 호출에 연결했다. receipt→다음 `PumpWall` 최댓값은 **2.851ms**였다. 이 구간의 frame 974에서 센서 post-physics 처리에 **2.180ms**가 걸렸고, 같은 프레임의 `Sync()`는 **0.006ms**였다. 정상 프레임 전체에서 `Sync()` p95는 **0.007ms**, 최댓값은 **0.477ms**였다.
- **두 번째 회차의 첫 보호.** 18.915초 정상 주행, 15.861초 정속 뒤 UE frame 2183에서 보호가 선택됐다. 직전 frame 2182의 receipt→다음 `PumpWall`은 **2.695ms**, 그중 `Sync()`는 **0.021ms**였다. Frame 2182의 `BeforeTick`→`AfterTick`은 **4.563ms**, 스레드 CPU 시간은 **3.976ms**였다. Frame 2181의 같은 구간은 **1.133ms**였다. Frame 2183에서 NX 발행 시 가장 여유가 있었던 실패 후보 33493도 발행 여유 **−0.187ms**, UE preview 여유 **−1.898ms**였다.
- **두 번째 회차의 긴 프레임 대기.** 보호 이후 frame 2201의 receipt→다음 `PumpWall`은 **33.620ms**였고, 그중 **30.867ms**가 `FFrameEndSync::Sync()`에 들어갔다. 이 호출의 게임 스레드 CPU는 **0.862ms**, 자발적 문맥 전환은 **32건**이었다. 같은 프레임의 월드 스냅샷과 센서 후처리는 각각 **0.316ms**, **0.083ms**였다. 이전 frame 2200의 RGB·Depth readback 완료 시각은 `Sync()` 호출 구간과 겹쳤다. 이 겹침으로 어떤 렌더 작업이 호출 복귀를 지연시켰는지까지 판정할 수는 없다.

수십 ms의 프레임 간 대기가 생긴 한 사례를 `FFrameEndSync::Sync()`에 연결했다. 이 사례는 첫 보호 후 18프레임에 발생했다. 이전 회차의 22.879ms가 같은 호출에서 발생했는지는 아직 확인되지 않았다. 정상 주행 구간에서 긴 동기화 대기가 다시 발생하면 그 앞의 렌더 작업과 호출 내부의 fence 완성 시각을 연결할 수 있다.

두 회차 모두 4,900개 물리 receipt와 카메라·AI 490/490을 검증했고, 만료된 정상 권한 적용은 0건이었다. 30초 정속과 정상 종료는 1/2회였다. 두 시험 종료 후 원래 UE 모듈을 복원했다. 관련 Native 회귀 21/21과 동적 호출·시간 기록 분석 검사를 통과했다. [실측 JSON](m12-ue-interframe.json)

## 재현

격리된 UE 모듈은 `build_endurance.py --wall-camera --wall-engine-timing`으로 빌드한다. 시험은 `STRATADRIVE_M12_STATE_PATH=1`, `STRATADRIVE_M12_INTERFRAME=1`, `STRATADRIVE_M12_FRAME_SYNC_PROBE=/path/to/frame-sync.so`를 사용한다. 원본 wrapper와 감사 출력은 `/e/stratadrive-m12-4/interframe-fe5f474c`에 있다.

```bash
base=/e/stratadrive-m12-4
python3 deploy/m12_2r/audit_host_supply.py --game-thread-only \
  "$base/m124-hs-curve-receipt-rframe01" "$base/m124-hs-curve-receipt-rframe02"
```
