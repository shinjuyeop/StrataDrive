# Host와 Orin NX 계측

| 비교 목적 | 조건과 결과 |
| --- | --- |
| 같은 입력에서 연산·전송 비용 비교 | [M12 기준 자산](../deploy/README.md#reference-자산)과 아래 계측 항목을 사용한다. |
| 분산 기능과 실시간 주행 비교 | [분산 기능 SIL](../deploy/m13-functional-sil.md)과 [저속 실시간 주행](../deploy/m13-24-active-endurance.md)을 각각 확인한다. |
| 실시간 부하와 제어 확인 | [자원과 기록](../deploy/m13-24-active-endurance.md#운행-중-자원과-기록)에서 메모리·온도·전력과 기록 용량을, [권한별 주행](../deploy/m13-24-active-endurance.md#실제-권한별-주행)에서 계획 적용률·보호·종료를 확인한다. |

## M12 Reference 계측

아래는 2K·10Hz 기준 입력의 비교 절차다. 다른 보드와 비교할 때는 장면·모델·설정과 측정 구간을 먼저 고정한다.

[M12-0 Ethernet·clock 실측 및 예산](../deploy/m12-0-orin-nx.md#host-nx-network) ·
[M12-1 동일 입력 Host–NX 단독·동시 성능](../deploy/m12-1-orin-nx.md#15w-성능) ·
[M12-1B MAXN 인지·무손실 전송](../deploy/m12-1b-orin-nx.md)

| 측정 범위 | 남길 기록 |
| --- | --- |
| 실행 환경 | Git commit·실행 파일·모델/프로파일 해시, CARLA/JetPack/L4T/ORT, 전원 모드·클록 정책, 카메라 원천과 시각 도메인, 네트워크·시나리오·seed |
| 기준 입력 | RGB·Depth 2560×1536 및 10Hz, 10ms 물리, 20Hz 계획, 50Hz Controller, 기준 프로파일의 장면 수명·명령 유효기간 |
| 센서에서 물리까지 | 원래 frame·sequence·capture, 전달·수용·실행 시각, 영상 전처리/추론/후처리, scene age, 계획/제어/Actual까지의 지연 p50/p95/p99/max와 기한 초과·누락 건수 |
| 자원 및 응답 | CPU/GPU 사용률·메모리·온도·전력·클록, 큐·드롭·재시작, Learned 실제 사용률, 보호와 정상 정차·인계·HV-off·Complete, P05/Actual 계보 |

같은 시나리오·seed의 GUI OFF/ON을 각각 측정한다. 두 모드에서 Reference 원본 렌더링과
독립 GT 기록을 유지하고, 화면용 카메라나 overlay 비용을 별도로 기록한다. 영상 codec의
쌍별 용량·CPU 시간, 송수신 큐, 4-frame 위상 위반, 부하 중 제어 RTT와 clock bridge
불확실도를 포함한다. 편도 지연은 bridge 오차를 포함한 범위로 보고한다. 처리율·M11 기능
결과·M10 정상 정차 이관 게이트의 판정을 각각 남긴다.
[M12 단계별 종료 기준](../deploy/m12-0-orin-nx.md#m12-단계별-구현과-종료-기준)

실행별 새 저장 경로를 쓰고 원본은 외부 보관 경로에 둔다. 시뮬레이션 시간과 wall-clock을 구분해
요약·버전·해시·재현 명령과 독립 감사 결과를 남긴다. 대표 기능 시험과 계측 도구는
[기존 시험 계획](../docs/test-plan/README.md), 파일 처리 기준은
[산출물 보관·복원](../docs/test-plan/artifact-storage.md)을 따른다.
