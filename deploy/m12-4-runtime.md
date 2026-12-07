# M12-4 저속 곡선과 Host wire 계측

기준은 `ca069beb`의 RB1이다. 0.5m/s 곡선 세 번째 회차에서 누락된 NX 실행 슬롯과 Host wire 기록 거부를 원본 시각으로 추적했다. 원래 2ms release, 4ms watchdog, 10ms 물리, expiry·보호, 512개 wire 대기열과 WAL 내구성을 유지한다. 원본 루트는 Host `/e/stratadrive-m12-4`다. [RB1 결과](m12-runtime-rebaseline.md)

## 비교 조건

1. RB1 Host `4f6ee3db`·NX `6e5a049d`의 0.5m/s 30초 곡선과 Runtime 프로파일로 재현한다. NX에는 별도 tracefs instance를 만들고, CPU 2·6의 스케줄 전환과 IRQ, 해당 CPU로의 wakeup, 두 owner의 syscall만 수집한다. 2MiB/CPU 순환 버퍼에서 첫 대상 guard 검출 전 12ms·후 6ms를 보존한다. 결손 없이 종료하면 quiescence 30ms 전의 동일 길이 구간을 참고용으로 보존한다. clock은 NX watchdog과 같은 MONOTONIC이고 텍스트 trace 해상도는 1µs다.
2. 같은 경로에서 Host에 `STRATADRIVE_M12_WIRE_TIMING=1`을 주어 기존 Runtime publication 생략을 유지한다. wire의 최대 쓰기·pickup과 최초 거부 시각을 기록한다. Host에서 15ms 간격으로 writer의 상태·대기 위치·runqueue 누계를 읽고, 매체 누계에는 실제 wire 장치를 포함한다. NX binary와 통신은 같은 조건으로 유지한다.
3. 저장 매체 비교에서는 Host wire만 엔진 spool과 함께 쓰던 `/dev/sda1`에서 별도 회전 디스크 `/dev/sdb1`로 옮긴다. 엔진 spool은 `/dev/sda1`, SQLite WAL은 `/dev/nvme0n1p4`다. 한 쌍의 처리량, 최장 쓰기, 대기열, 정상 보호·종료를 비교한다. 채택 전에는 진단 probe를 끄고 독립 30초 곡선 세 회차를 최초 회차부터 집계한다. 원래 RB1 곡선 2/3은 별도 이력이다.

## 원래 결손의 관측 범위

원래 실패에서 Front와 Power의 직전 루프가 겹친 NX 시각 272835970661887–272835974268544ns 사이에 다른 7개 역할의 실제 본문 시작을 확인했다. CPU 0에서 두 대상의 독립 monitor도 각각 두 번 실행됐다. 그 구간에 Front·Power owner 본문은 기록되지 않았다. 원래 회차에 커널 스케줄 전환 원본은 없다.

## 재현

`run_integrated.sh`의 RB1 4900/30000 곡선 설정과 새 회차 이름을 사용한다. 커널 계측 시 아래 첫 명령을 별도 셸에서 먼저 시작한다. `NX_RUN`은 NX의 새 회차 절대경로, `RUN`은 Host 원본 경로다. 계측기는 두 owner PID와 private watch를 확인한 뒤 시작하고 해당 instance를 종료 시 해제한다. writer 표본도 별도 셸에서 시작한다. 실측 판정은 `runtime-verdict.json`, `stability.json`, `route-audit.json`과 원래 9개 guard에 따른다.

```bash
ssh orin "sudo -n taskset -c 0 python3 - '$NX_RUN'" < deploy/m12_2r/capture_owner_schedule.py > "$RUN.schedule.json"
python3 deploy/m12_2r/sample_wire_thread.py "$RUN" > "$RUN.writer-cpu.csv"
python3 deploy/m12_2r/audit_owner_schedule.py "$RUN" "$RUN.schedule.json"
```

도중 관측을 바탕으로 같은 `/dev/sda1`에서 두 번째 후보를 고정했다. 기존 wire writer의 쓰기 한 건에서 51.350ms의 지연과 Linux folio 대기, 별도 디스크에서는 56.668ms의 지연과 ext4 블록 매핑 대기를 관찰했다. 저장 위치 변경만으로 개선을 확인하지 못했다.

두 번째 후보는 Host가 첫 wire 레코드를 교환하기 전에 원래 ext4 파일의 블록을 미리 할당한다. `STRATADRIVE_M12_WIRE_RESERVE=1`에서만 동작한다. 실제 49초 원본 약 316.5MB를 근거로 예정 프레임당 80KiB, 4,900프레임에 401,408,000B를 예약한다. 파일 길이는 0에서 시작하고 추가 수신도 허용한다. 이미 기록된 원본 길이와 순서를 보존하고 종료 후 미사용 할당분을 회수한다. 공간 확보에 실패하면 주행 초기화를 중단한다. SQLite, 물리, 큐 용량, 송수신 형식은 기존 계약을 따른다. 계측 회차에서 정상 주행과 writer 대기 개선을 확인한 경우에만 같은 저장 위치에서 부가 계측을 끈 곡선 3회를 독립 평가한다.

## 진단 결과

| 경로와 관측 설정 | Host wire 최고 대기열 / 512 | 최장 write | 그 write 중 writer 표본 | 관측 결과 |
| --- | ---: | ---: | --- | --- |
| 0.5m/s 곡선, RB1 실행물 + NX 커널 계측 | 미계측 | 미계측 | 미계측 | wire 수용 실패로 14.600초 정상 대역 뒤 보호. 두 대상 guard 결손은 없었다. |
| 같은 곡선, 기존 디스크 + wire 계측 | 140 | 51.350ms | 3개 모두 D, `folio_wait_bit_common` | 정상 대역 30.180초, 물리·정산·EndAck PASS |
| 같은 곡선, wire만 별도 디스크 | 152 | 56.668ms | 4개 모두 D, `ext4_da_map_blocks` | 양 프로세스 정상 종료, 독립 원본 감사 PASS |
| 같은 곡선, 기존 디스크에 사전 할당 | 126 | 46.393ms | 3개 모두 D, `folio_wait_bit_common` | 401,408,000B 요청·401,412,096B 할당, 최초 wire 이전 논리 길이 0 |
| 2.0m/s 직선, 기존 디스크 + wire 계측 | 10 | 0.460ms | 1개 R | wire 정상 drain. NX Plant watchdog으로 정상 주행 종료 |

D는 커널의 중단 불가 대기 상태다. 같은 디스크의 첫 계측에서는 51.350ms짜리 쓰기 중 세 표본의 runqueue 대기 누계가 모두 863,629ns로 같았다. 쓰기 호출 안에서 파일 페이지를 기다린 구간을 확인했다. 첫 재현의 실제 `Plant wire writer full`에는 동일 시간대의 writer 표본이 없으므로 그 회차의 내부 대기 위치는 미확정이다. 별도 디스크에서도 block 매핑 대기가 발생해 저장 위치만 변경하는 후보는 채택하지 않았다. 예약 회차에도 folio 대기가 남았고 위 비교는 조건별 한 회차다.

2.0m/s 직선의 정상 목표 대역은 21.360초였다. CPU 3의 NX Plant owner 8, 슬롯 22398은 원천 release 274857545302246ns에 대해 274857545317852ns에 시작해 274857557561429ns에 끝났다. 본문 wall 12.244ms, thread CPU 0.218ms였고 4ms 기한 이후 10.256µs에 검출됐다. Host wire는 119,665건·288,955,695B를 모두 배출했다. 기존 RB1의 2.0m/s Host wire 실패와 이번 NX Plant 기한 초과는 각각 독립 실패로 기록한다. 해당 속도는 정상 정차 요청에 도달하지 못했다.

저장 매체 비교 회차에서 실행 중인 launcher 파일에 새 manifest 출력을 추가하면서 두 프로세스가 종료한 뒤 셸의 후처리 구문 분석이 실패했다. 해당 회차의 원래 trace·양단 wire·WAL·watch를 그대로 두고 journal, 통합, 정상, route 및 분야별 감사를 다시 실행했다. 성공한 사후 감사와 launcher 반환 코드 2를 각각 기록한다. 사전 할당 후보의 진단·인수부터 launcher 본문을 시작 시 한 번 읽어 실행했다.

wire 음성 대조에서는 실제 Linux pipe 소비자를 지연시켜 512개 대기열 포화와 append 거부·drain 실패를 확인했다. ASan+UBSan과 TSan 각각에서 정상 64건, 지연 사례에서 수락한 모든 518건의 시각 순서·길이·payload 바이트를 검증했다. 지연 사례의 최초 거부는 두 구성 모두 실제 쓰기 호출 중이었다. 실제 ext4 테스트에서 공간 예약 후 길이 0, 기록 완료 후 12,345B payload 보존 및 여유 블록 회수, 비어 있지 않은 파일의 예약 거부를 확인했다.

## 사전 할당 후보의 독립 검증

| 0.5m/s 30초 곡선 | 목표 대역 | 정상 정차 | 종료·최종 판정 |
| --- | ---: | --- | --- |
| 사전 할당 + writer·커널 계측 | 30.180초 | 요청→Complete 1.876초 | 최종 EndAck, 통합 PASS. 후보 비교용 1회 |
| 사전 할당만 적용한 첫 인수 | 30.180초 | 요청→Complete 1.887초, HV-off 확인 | 정차 후 Front watchdog 검출, Host 보호 232프레임, EndAck 미완료. 통합 FAIL |

첫 인수에서 경로 횡오차 p95는 2.95mm, 곡선 노출은 30.20초였다. 정상 주행 3,430프레임과 전체 물리 4,900프레임, WAL 9,800건을 확인했다. 정상 정차 완료 10.977초 후 Front의 CPU 2 슬롯 23346에서 본문 시작·종료가 모두 0이었다. 원천 release 275339821270056ns, 기한 275339825270056ns, 독립 검출 275339825281321ns였다. 이어서 Host에서 한 번 누락된 10ms 물리 release를 원래 clock bridge로 NX에 사상한 구간은 275339843291764–275339843930986ns다. 그 하한도 Front 검출보다 18.010ms 늦다.

Front의 직전 서비스 루프는 2.201ms 동안 thread CPU 0.052ms를 사용했다. 루프 반환 시각이 누락 슬롯의 2ms 실행 시작 구간 끝을 12.244µs 지나 다음 poll이 선택됐다. 그 다음 요청의 실제 기상 지연은 6.940µs였다. 이로써 어느 슬롯이 건너뛰어졌는지 확인했고, 해당 루프의 커널 대기 위치는 독립 인수 원본에 없다. 이 회차가 첫 시도여서 3/3 조건을 충족할 수 없었다. 나머지 두 인수와 이 후보의 새 직선 인수는 실행하지 않았다. RB1의 8초·30초 직선 각각 3/3, 곡선 2/3을 기존 기준으로 유지한다. [실행 슬롯 선택](../simulation/runtime/rolling_execution_watch.hpp) · [RB1 기준](m12-runtime-rebaseline.md)

### 후속 커널 진단

첫 진단 재현에서는 정상 주행 권한을 얻기 전 Drive가 `LocalInputsUnavailable`을 기록했다. NX 275534186887115ns에서 속도·HV 취득 age는 12.051ms, HV의 원천 dependency age는 30.191ms였다. 해당 프로파일의 30ms 계약을 0.191ms 초과했다. Host 독립 보호 선택은 NX 환산 275534187524706–275534187939173ns였다. 9개 watch에는 시한 위반 검출이 없었다. Host는 물리 4,900프레임을 정산했고 정상 선택은 0이었다. Central이 fixture의 프로세스 snapshot 전에 종료돼 통합 원본 감사와 당시 커널 수집기 연결이 완료되지 않았다. 해당 회차를 실패로 남겼다.

별도 진단에서만 Front PID를 시작 시점의 signal thread가 속한 프로세스에서 확인하도록 수집기를 수정했다. 같은 실행의 watch가 보고한 owner TID와 사후 대조한다. 보존 구간의 CPU 범위, dropped events와 commit overrun도 검사한다. 순환 버퍼의 더 오래된 기록이 덮어쓰인 횟수는 별도로 남긴다.

수정 후 같은 설정의 진단에서 Front 실행 활성화 162.663ms 전에 수집을 시작했다. 목표 대역 30.180초, 정차 완료 1.867초, 4,900프레임 정산과 양단 EndAck를 확인했다. 원본에 Front·Power 결손이 없어 보존된 18ms는 정상 종료 참고 구간이다. 그 안의 wake→실행 최대는 Front 4µs, Power 20µs였다. 이 진단은 앞선 인수 0/1과 별도로 집계했다.

## 다음 비교와 검증 범위

0.5m/s 곡선에서는 Front의 서비스 루프 안에서 CPU를 쓰지 않은 2ms가 어디에서 발생했는지 우선 확인한다. 같은 빌드·저장 위치·부하에서 실제 슬롯 누락과 겹치는 `sched_switch`, wakeup, syscall 및 IRQ를 같은 NX 시계로 대조한다. 2.0m/s Plant 본문은 CPU 3의 별도 원인이므로 해당 owner의 구간을 따로 측정한다. 정상 권한 이전의 Drive HV 만료는 동일 acquisition·dependency 시각과 Host 송신→NX 선택 경로를 사용해 추적한다. 독립 실패 세 건을 하나의 주기 조정으로 처리할 근거는 없다.

사전 할당은 선택형 실험으로 유지한다. 2ms/4ms, HV 30ms, 물리 10ms, solver, 원본 기록 수용 및 안전 보호 계약은 RB1 값을 사용한다. M12-5와 M13 실시간 통합 인수는 열려 있다. 고속 검증은 M14의 속도별 ODD 계획에 따른다. [M14 검토](m12-review.md#m14)

회귀는 Host native 1,715개와 별도 M4 논리 17개, wire 4개가 모두 통과했다. WAL은 헤더·receipt·settlement 기록 직후의 프로세스 강제 종료, 중복, writer 잠금의 다섯 조건에서 내구성을 확인했고 정상 회차에서 drain을 확인했다. 각 회차의 실행물 SHA-256, 원본 경로, 판정 및 CARLA 모듈 복원 영수증은 [실측 결과 JSON](m12-4-results.json)에 수록한다.
