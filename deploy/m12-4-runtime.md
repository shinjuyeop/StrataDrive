# M12-4 저속 곡선과 Host wire 계측

기준은 `ca069beb`의 RB1이다. 최초 0.5m/s 곡선 세 번째 회차의 4ms 결손과, Host wire writer의 독립적인 수용 실패를 조사한다. 원래 2ms release, 4ms watchdog, 10ms 물리, expiry·보호, 512개 wire 대기열과 WAL 내구성을 유지한다. 원본 루트는 Host `/e/stratadrive-m12-4`다. [RB1 결과](m12-runtime-rebaseline.md)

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
