# M12-2R 최종 실행물의 정상 운용 시험

**R3 FAIL.** 최종 Low 프로파일의 최소 lifecycle 20/20, A4, 8초 직선 3/3을 확인했다. 30초 직선과 0.5m/s 곡선은 각각 1/3이었고 속도 확대와 300초 정상 운용 인수도 남았다.

2026-12-07 인수 당시 main은 `2b814b34c6e418ecdf94a31a2c1f186db68bb50a`였다. 로컬에는 추적 파일 14개의 변경과 미추적 파일 4개가 있었고, 실행 중인 시험은 없었다. 마지막 회차 `m12v3-long01`은 감사까지 끝난 실패였다. 이 문서에서 회차 이름은 `final-r3-v3/raw/m12v3-` 뒤의 이름이다.

## 30초 직선과 저장장치

세 회차의 실행물·서버 옵션·NX 실행 조건이 일치했고 run UUID는 세 개였다. 기존 50ms bounded clock·±1,200ppm, 50Hz Controller, 2ms ECU 실행 기회·4ms watchdog, 30ms HV 의존시간·2ms staging reserve, 1ms actuator 적분과 SpeedPI 1.4/0.08을 적용했다. 각 회차에서 실제 10ms 물리 4,900개, 320-bin solver, receipt·EV 정산 각 4,900개, WAL 9,800항목을 기록했다. 보호가 선택된 이후의 물리도 이 수에 포함된다.

| 회차 | 연속 속도 대역 | 정상 / Host 보호 프레임 | UE / Host Plant / NX | 정차·HV-off·Complete·EndAck | 판정 |
|---|---:|---:|---|---|---|
| long01 | 11.090초 | 1,414 / 3,404 | 0 / 1 / 1 | 미완료 | FAIL |
| long02 | 30.180초 | 3,429 / 0 | 0 / 0 / 0 | 완료, 마지막 durable frame 5,363 | PASS |
| long03 | 19.930초 | 2,298 / 2,521 | 0 / 1 / 1 | 미완료 | FAIL |

- **long01**. NX rear owner의 슬롯 7490은 start·end가 0이었다. 직전 wake 기록의 작업은 경과 4.136ms, CPU 0.075ms였다. 독립 monitor는 4ms deadline 14.3µs 뒤에 검출했다. rear 보호, Drive fault, Central 보호가 뒤따랐고, Host의 보호 선택은 NX 검출 후 3.445–3.780ms 범위였다. 실행을 가로막은 커널 이벤트나 I/O 호출은 이 자료로 식별할 수 없다. 이전 정상 명령의 최소 선택 여유는 2.243ms였고 갱신은 296/296이었다.
- **long02**. 목표 대역 뒤 NormalStop 시작부터 Complete까지 1.877초였다. 마지막 물리 frame, durable frame 및 NX EndAck가 일치했다. Host wire 314,464,998바이트를 기록했다.
- **long03**. Central이 NX 시각 265959557684018ns에 `carla-speed-input`을 기록했다. 이 분기는 속도 요청 생성 실패와 coordinator 수용 실패를 함께 기록한다. 9개 watchdog 파일에서 fault 시각이 기록된 항목은 없었다. Host 보호 선택 시각의 NX 범위는 265959557899332–265959558561626ns였다.

WAL의 활성 디렉터리는 `~/stratadrive-m12-curve/wal`이며 NVMe의 `nvme0n1p4`에 있다. v2는 고속 wire도 같은 위치에 기록했다. v3의 wire와 엔진 spool은 `/d/shin/stratadrive-m12-2r-v3-retained`의 Toshiba `sda1`, raw와 보존 사본은 `/e/stratadrive-m12-2r-review`의 WDC `sdb1`에 있다. long01의 WAL 디렉터리 심볼릭 링크는 시험 후 이관된 사본을 가리킨다. 새 회차는 시작 전 `df -B1`, 런타임 링크 및 writer 결과를 보존했다.

| 회차 | WAL 최고치 / 64 | 최대 pickup (ms) | 가장 긴 기록 배치 (ms) | 해당 배치 writer CPU (ms) | probe의 완료 물리 수 |
|---|---:|---:|---:|---:|---:|
| v2-long01 | 64 | 166.260 | 170.069 | 0.269 | 3,423 |
| v2-long02 | 64 | 213.252 | 222.825 | 0.121 | 3,238 |
| v3-long01 | 4 | 5.162 | 14.782 | 3.745 | 4,900 |
| v3-long02 | 6 | 9.998 | 19.994 | 1.263 | 4,900 |
| v3-long03 | 2 | 1.011 | 9.234 | 1.266 | 4,900 |

v2 두 회차의 writer는 queue 포화를 보고했다. raw의 첫 회차 완료 물리 수는 인계 메모의 약 3,234와 차이가 있다. v2의 최댓값은 writer가 SQL 배치를 처리한 경과 시간이다. `disk-writes.csv`의 약 1초 구간에서 NVMe의 누적 write_ms 증가 최댓값은 각각 86,529와 119,528ms였다. 동시 요청의 시간이 누적될 수 있다. 이 원본에는 개별 fsync의 시작·끝이나 writer가 대기한 이유가 없다. 650ms의 단일 I/O 지연은 확정할 수 없다.

v3-long02의 첫 물리 적용 후 29.53–47.55초 사이 NVMe는 93.18MB, wire·spool 디스크는 293.79MB, raw 디스크는 3.62MB를 썼다. 시스템 전체 `nr_written` 증가는 395.15MB였다. 장치 및 시스템 전체 카운터에는 다른 프로세스도 포함된다. 실제 정상 wire 부하로 30초를 넘긴 이 회차에서 WAL 포화 없이 최종 정산을 확인했다.

## 실행물과 기존 근거

| 구성 요소 | 실제 SHA-256 |
|---|---|
| 설치되어 있던 CARLA와 봉인 사본 | `4a405bc2d74f20f0a62a5557acf805fea04173b465f0f180bf0ea0ad055d7e9b` |
| Host Plant | `335f4b9bb916b966fe7eff94cd9b26f0268b63efb1c499380cec9c059fc2f70d` |
| 원격 NX adapter | `a26bc3d3ad176d6d8f6fbd33911d7bd5d82839e63712c3e1484f6db9b22c01b2` |
| 주행 launcher m7_1o_run.py | `55c20c66f8ea1a38388c09aa7ac2f6e659031528fbb9a73db08de74b45690263` |

Host 실행물은 `/e/stratadrive-m12-2r-review/final-build`, NX 실행물은 `~/stratadrive/m12-2r-164048f5/build-m12-2r-final`에 있다. NX에서 실행물과 두 C++ 소스 해시를 직접 대조했다. 봉인 모듈의 M7NoDrivePort.cpp와 작업 트리의 차이는 빌더가 치환하는 include 경로 두 곳이었다. 기존 바이너리를 재사용했다. NX 후보에 들어 있는 fixture 종료 대기 변경(2.5→7.5초)은 별도로 추적한다. NormalStop 자체의 제동 5초·종료 2초, ECU 2ms 기회·4ms watchdog, 원래 timestamp·expiry·HV 의존시간, WAL durability를 유지한다.

Gemini의 NullRHI 원인 분석과 이전 성공·실패 원본은 `/e/stratadrive-m12-2r-review/track-a`에 있다. Low에서 EarlyZPass 초기값을 2로 고정해 문제를 유발하는 런타임 전이를 피했다. 이 설정의 기존 진단 3회는 모두 탐지 0건이었다. 해당 증거는 이 실행 조건에서의 우회 결과다. 기존 최소 lifecycle 20/20은 Epic 조건이었다. 이전 빌드 및 R4 기록은 [기존 lifecycle·지속 운용 보고서](m12-lifecycle-endurance.md)에서 추적할 수 있다.

## 짧은 직선·곡선·속도 확대

8초 직선은 동일 실행물의 독립 세션 **3/3 PASS**였다. 각 800프레임, 연속 속도 대역 0.610초(프로파일 요구 0.500초), 정상 정차·HV-off·Complete·EndAck 및 UE·Plant·NX 종료 0을 확인했다. v2 성공 회차는 이 집계에서 제외했다.

0.5m/s Town04_Opt 곡선은 **1/3**이었다. Pure Pursuit 경로, NX pose 계보 및 속도 대역을 보존했다. 완주하지 못한 회차의 오차는 보호 전 정상 표본에서 구했다.

| 회차 | 연속 속도 대역 / 곡률 대역 | 최대 과속 | 횡오차 p95 | 방향 오차 p95 | 결과 |
|---|---|---:|---:|---:|---|
| curve01 | 0 / 0초 | 목표 미도달 | 0.0004m | 0.084° | 274프레임. Host publication 기록 중단, probe 1, UE 130, Plant·NX 1 |
| curve02 | 30.180 / 30.200초 | 4.927% | 0.0030m | 0.091° | NormalStop Complete 이후 Power watchdog. UE 0, Plant·NX 1, EndAck 미완료 |
| curve03 | 30.180 / 30.150초 | 4.932% | 0.0029m | 0.093° | 4,900프레임, 정차·HV-off·Complete·EndAck, 전 프로세스 0 |

curve01의 첫 Host 오류는 `proof publication writer full`이며 WAL 최고치는 2/64였다. 이때 별도 작업이 raw 디스크의 대용량 자료를 삭제하고 있었다. 원본은 해당 작업이 writer를 지연시킨 시간을 식별하지 못한다. 외부 작업 종료와 회귀 완료를 확인한 뒤 curve02를 실행했다. curve02는 Power owner 슬롯 20044의 start·end가 0이었고 4ms deadline 10.5µs 뒤에 monitor가 검출했다. curve03은 같은 경로와 같은 설정에서 종료까지 확인했다.

| 속도·경로 | 속도 대역 | UE / Plant / NX | 결과 |
|---|---:|---|---|
| 1.0m/s 직선 | 30.180초 | 0 / 0 / 0 | 주행·경로·종료 감사 통과. NormalStop 2,897.200ms로 기존 2,500ms 인수 한도 초과 |
| 1.0m/s 곡선 | 0초 | 0 / 1 / 1 | Host wire writer 수용 실패, EndAck 미완료 |
| 2.0m/s 직선 | 1.330초 | 0 / 1 / 1 | Host wire writer 수용 실패, EndAck 미완료 |
| 2.0m/s 곡선 | 11.151초 | 0 / 1 / 1 | frame 3,872에서 Host 보호, EndAck 미완료 |

2.0m/s 곡선의 직전 정상 명령은 보호 선택 0.318ms 전에 만료됐다. Host 보호의 NX 시각 범위는 267967122019983–267967122660529ns이며 NX Drive fault는 그보다 18.533–19.174ms 뒤였다. `acceptance/m12v3-curve201-interruption.json`에는 전후 Host/NX 양쪽 wire와 UE ingress를 대조한 후보 34개가 있다. 네 속도 확대 회차 모두 보호 tail을 포함해 물리 4,900프레임을 기록했다.

NX fixture의 추가 관찰 시간을 인수 기준과 구분했다. 1.0m/s 직선의 기존 launcher 원본은 `stability.json` 및 `route-audit.json`에서 PASS를 반환했다. 인계 전 2,500ms 기준을 사후 감사에도 명시하고 Central의 원래 요청·완료 시각으로 다시 판정했다. 원본과 최종 판정을 각각 보존했다. 최종 0.5m/s의 성공 회차는 모두 이 기준에서도 통과했다.

당시 main의 로컬 시험 대기 한도는 2.5초였고, NX는 7.5초를 사용했다. 해당 NX 소스의 SHA-256은 `bfffeb4d411447eae6bf9ad87aa36c0d0c89fc9264f7d173353a65ec546e8dfe`이고 정확한 diff는 `acceptance/frozen-nx-fixture.patch`에 있다. [현재 시험 어댑터](../tests/integration/someip/front_adapter.cpp)는 기본 제동·종료 시간과 0.5초 여유를 더해 최대 7.5초까지 기다린다. 실행 전체의 제한과 4ms 감시 기한, 위 회차의 2.5초 사후 판정은 유지한다.

**300초 운용은 미실행이다.** 저장 공간을 확보했지만 최종 30초 직선·곡선의 정상 반복이 각 1/3이라 선행 조건을 충족하지 못했다. 300초 동안의 시계 안정성·명령 수용 여유·실행 누락·기록량·종료는 미검증이다. long02에 한해 시계 갱신 968/968, 최소 명령 여유 1.983ms, 최대 과속 4.930%를 확인했다.

## 최종 프로파일의 lifecycle과 A4

Town03_Opt 최소 lifecycle을 서로 다른 UE 프로세스에서 20회 실행했다. 모든 result.json의 실제 argv에서 Low, NullRHI, EarlyZPass 초기값 2 및 최종 모듈 해시를 확인했다. 20회 모두 지도를 로드했고 엔진 자체 타이머로 종료했으며 강제 종료 없이 코드 0을 반환했다. 각 회차의 원본은 `acceptance/lifecycle-runs/a1-01`부터 `a1-20`까지다. 차량을 생성한 전체 운용 회차의 종료 판정은 위 표에 따로 기록했다.

이전 수동 A4에는 model identity·geometry 검사에서 중단된 시도가 남아 있다. 이번 `a4-01`은 공식 `m7_1q_probe.py`와 그 프로토콜을 구현하는 `m7_wheel_shadow`를 사용했다. 차량 바인딩과 320-substep solver work 400구간, receipt·EV 정산 각각 400개, actor 제거와 월드 설정 복원을 확인했다. native·client·UE 실제 종료 코드는 모두 0이었다.

마지막 UE 종료 후 원래 CARLA 모듈을 복원했다. 설치 경로 파일을 다시 읽은 SHA-256은 `099f15274e768049c774166b17eb55838e672f9098f7d9e9f89aeddab6f81134`이다. 복원 출력과 독립 해시는 `acceptance/restored.json`, `acceptance/restored.sha256`에 있다.

## 보존 및 재현

최종 원본은 `/e/stratadrive-m12-2r-review/final-r3-v3` 아래에 있다. `raw/<label>`은 UE·Host·NX 및 launcher의 원래 결과, `acceptance/`는 추가 감사·공간 확인·회귀, `retained/{wal,wire,spool}/<label>`은 외부 저장소에서 복사한 증거다. 원래 실행 경로의 파일과 보존 사본의 SHA-256을 대조했다. NX 원본은 `~/stratadrive/m12-2r-164048f5/results/<label>`이다.

보존된 Host native 실행물로 회귀를 다시 수행했다. native 1,711/1,711, wire 4/4, WAL 6/6, M4 15/16이었다. M4에서 실패한 `M4AsyncRuntime.TransportTraceCorrelatesOriginalAuthorityWithoutChangingPhysicalResponse`는 기준 실행과 일치했다. D-FINE·GRU·설정 해시, 기존 Git LFS 목록 35개, 사용자 수정 `docs/test-plan/artifact-storage.md` 및 `tools/m10_quality_shadow_trial.py`의 내용 해시를 대조했다. M11·Reference SIL·M12-2B·R4는 기존 근거를 보존했다.

같은 Host와 NX에서 다음 명령으로 원본을 재감사할 수 있다. 각 명령은 판정에 따라 종료 코드를 반환한다.

```bash
r=/e/stratadrive-m12-2r-review/final-r3-v3
python3 deploy/m12_2r/audit_repeats.py "$r/raw"/m12v3-short{01,02,03} --ticks 800 --plateau-ms 500
python3 deploy/m12_2r/audit_repeats.py "$r/raw"/m12v3-long{01,02,03} --ticks 4900 --plateau-ms 30000
python3 deploy/m12_2r/audit_repeats.py "$r/raw"/m12v3-curve{01,02,03} --ticks 4900 --plateau-ms 30000
python3 deploy/m12_2r/audit_route.py "$r/raw/m12v3-curve03" tests/integration/carla/scenarios/m8_curve30_v1.json 0.5
python3 deploy/m12_2r/audit_stability.py "$r/raw/m12v3-straight101" --ticks 4900 --plateau-ms 30000 --target-mps 1.0
python3 deploy/m12_2r/inspect_interrupted_release.py "$r/raw/m12v3-curve201" --target-mps 2.0
(cd "$r/retained" && for manifest in *.sha256; do sha256sum --quiet -c "$manifest" || exit 1; done)
```

실제 시험 재현에는 봉인된 실행물을 사용한다. 아래 예시는 기존 원본과 겹치지 않는 새 회차 91을 사용한다. 캠페인의 실행 래퍼 `acceptance/run`은 Host/NX 공간과 실행 경로를 확인한 뒤 저장소의 `deploy/m12_2r/run_integrated.sh`를 호출한다. 공식 A4와 lifecycle의 명령행은 각 result.json에도 있다.

```bash
(
  set -e
  cd /d/shin/StrataDrive
  source build/m12-2-host/local.env
  review=/e/stratadrive-m12-2r-review
  acceptance="$review/final-r3-v3/acceptance"
  module=(python3 tools/carla/m7_nodrive/build_endurance.py --engine "$CARLA_ENGINE" --source "$CARLA_SOURCE" --output "$review/final-build/module")
  "${module[@]}" --install
  trap '"${module[@]}" --restore' EXIT
  bash "$acceptance/run" long 91
  bash "$acceptance/lifecycle" a4-91 a1-91
)
```
