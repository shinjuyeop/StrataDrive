# M12-RB 저속 Runtime 개발 계측

## RB1 실행 계약

기준은 `fb1a7924`의 v3 원본이다. M12-3 개발 계측은 승인된 저속 CARLA 전용 환경에서 시작한다. 실제 8 ECU, SOME/IP·CAN/P05, 독립 보호, 원천 시각과 권한, 10ms 단일 물리 writer와 EV 정산, WAL 내구성을 유지한다. 첫 후보는 ECU 2/4ms, 제어 50Hz, 계획 20Hz, actuator 1ms, solver 320, HV 30/30ms, staging 2ms, clock 50ms와 기존 제어기를 사용한다. 비영상 주행의 상류에는 fixture가 목표와 경로를 공급한다.

`STRATADRIVE_M12_RECORDING=audit|runtime|debug`로 같은 Host 실행물의 기록만 선택한다. 기본 Audit은 streaming 회차의 publication CSV를 필수로 요구한다. Runtime은 CSV writer를 생성하지 않고 대상 sequence 수를 센다. Debug는 해당 publication 시각을 선택 기록하며 손실·드레인 결과를 남긴다. 공통 wire 원본, 선택 P05, clock, 물리 receipt, 320-bin work, WAL, 9개 guard, 보호 사유, EndAck는 모두 계속 기록한다. Runtime에서는 미선택 proof의 최초 shared-slot publication 지연 분포를 판정할 수 없다.

독립 run UUID와 실행물 해시·프로파일·경로·속도·매체를 고정한다. 개발 측정에서 보호가 발생하면 정상 구간을 거기서 닫는다. 새로 고정한 최종 인수 설정에서는 0.5m/s 8초 직선, 30초 직선, 30초 곡선을 각각 **첫 회차부터 3/3** 집계한다. 결함 수정은 새 revision에서 시작한다. 300초 내구성·동일 CARLA actor 재가입은 OPEN, Thor·PREEMPT_RT·DDS/Zenoh와 고속 20→40→60km/h는 후속 범위다. [기존 판정](m12-v3-acceptance.md) · [M14 경계](m12-review.md#m14)

### 정차 개발 측정과 인수

0.5m/s의 v3 비교 기준은 요청→Complete 2.5초, 물리 정차는 차체 속도 절댓값 ≤0.001m/s와 네 solver wheel 정지다. 요청→첫 양의 제동압, 첫 요청 후 표본부터의 경로 길이와 시각, 실제 속도, 60ms 확인 및 원래 lease/ACK, 접촉기 개방·HV-off·Complete, durable EndAck와 프로세스 종료를 구분한다. 제동 5초와 ACK 후 PowerDown 2초 및 lease 만료를 유지한다. 첫 0.5m/s 후보는 Git 소스의 기존 2.5초 fixture를 사용한다. v3 NX의 7.5초 관찰 패치는 봉인되어 있다. 1.0/2.0m/s 확장은 속도별 거리·시간을 독립 근거로 정한 뒤 별도 revision에서 검증한다. M8 30km/h의 8.478초 물리 정차·9.278초 Complete는 단계 구분의 근거다. [모델 및 실측](../docs/test-plan/normal-stop-30-contract-review.md)

### 실행 순서

1. 기존 v3 모든 13회에 구 인수 판정과 분야별 판정을 함께 재생한다. 보존 위치는 `/e/stratadrive-m12-2r-review/final-r3-v3`다.
2. 동일 신규 Host/NX 바이너리의 Audit과 Runtime으로 0.5m/s 직선 8초를 비교한다. Runtime 30초 직선·곡선 첫 회차와 별도 대표 보호 시험을 수행한다. 짧은 설정은 800 frames/500ms 연속 대역, 긴 설정은 4,900 frames/30초 대역이다. 정상 회차의 추가 분모와 미측정 행을 공개한다.
3. 최초 오류의 원천 owner·release·시각을 확인한다. 반복 전 같은 실패를 다시 측정할 이유가 있는지 결정한다. NX AI는 기존 Reference와 shadow 자료로만 비교하고, 실제 차량 권한은 독립 품질과 wall-clock 연속 공급을 검증한 모델에 한정한다.
