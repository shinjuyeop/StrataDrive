# StrataDrive

**주행 계획이 조향·구동·제동으로 이어지는 과정을 CARLA에서 검증하는 분산 차량 소프트웨어 프로젝트입니다.**

Jetson Orin NX는 주행 계획과 가상 전자제어장치(ECU)를 실행하고, Host PC는 차량의 움직임과 배터리 상태를 계산합니다. 카메라 입력부터 바퀴에 힘이 전달될 때까지 각 단계의 기록을 연결해 제어 결과를 확인합니다.

[시작하기](#시작하기) · [아키텍처](docs/architecture/README.md) · [검증 결과](docs/project-status.md) · [로드맵](docs/roadmap.md) · [문서 안내](docs/README.md)

<p align="center">
  <a href="docs/media/carla/stop30.mp4?raw=1"><img src="docs/media/carla/stop30-preview.webp" width="768" alt="CARLA Town06 직선에서 차량이 시속 30km로 주행하다 제동하고 정지한 뒤 고전압 전원을 차단하는 모습"></a>
</p>

**30km/h 정상 정차** · 시뮬레이션 시간으로 진행한 제어기 기능 시험입니다. 속도와 전원 상태는 각 영상 프레임의 물리 기록에서 가져왔습니다.

[전체 영상 다운로드 · MP4 60초](docs/media/carla/stop30.mp4?raw=1) · [직접 실행하기](docs/carla-guide.md#주행-영상-보기)

## 제어 명령이 전달되는 과정

1. **인지와 위치 추정** — [영상 인지](physical_ai/perception/)로 주변 물체의 위치를 구합니다. GNSS·IMU·바퀴 속도로 [차량의 위치와 자세](central/vehicle_state/)를 추정합니다.
2. **계획과 제어** — 규칙 기반 Classical과 학습 기반 Learned가 [주행 경로와 속도](central/planning/)를 제안합니다. 제어기는 [검증을 통과한 계획](central/safety/)으로 가속과 조향을 계산합니다.
3. **명령 배분** — [Central](central/)이 [두 Zone](zone/)에 명령을 보냅니다. Front는 조향·마찰제동을, Rear는 구동·배터리·전원을 맡아 각 [ECU](vecu/)에 전달합니다.
4. **물리 응답** — ECU의 응답을 확인한 뒤 [물리 모델](simulation/)과 [CARLA](tools/carla/m7_nodrive/)에 적용합니다. 바퀴의 움직임과 소비·회생 에너지를 기록합니다.

[시스템 구성도](docs/architecture/README.md#orin-nx와-host의-분산-실행) · [SOME/IP와 CAN 통신 계약](docs/interfaces/README.md) · [속도 추종](deploy/m14-1-straight20.md) · [정지 차량](deploy/m14-1-stopped-car.md) · [횡단 보행자](deploy/m14-1-crossing.md)

## 실시간 주행 중 계획이 늦어지면

아래는 **0.5m/s 실시간 분산 시험**의 한 장면입니다. 새 Learned 계획이 제때 준비되지 않자 유효한 Classical 계획이 제어를 이어받았습니다. 약 **123ms** 뒤 Learned로 복귀했고, 그동안 차속은 약 0.499m/s를 유지했습니다.

<p align="center">
  <a href="docs/media/carla/town04-16583.png"><img src="docs/media/carla/town04-16583.png" width="382" alt="Town04 곡선의 실제 전방 카메라 영상, 프레임 16583"></a>
  <a href="docs/media/carla/handover.svg"><img src="docs/media/carla/handover.svg" width="382" alt="16583번 프레임을 기준으로 127ms 뒤 Classical로 전환하고 250ms 뒤 Learned로 복귀한 구간의 차속과 계획 출처"></a>
</p>

두 계획에 모두 필요한 센서 입력이 사라지면 보호 정차로 전환합니다. 검증 범위는 소프트웨어 기반 시뮬레이션(SIL)에 한정됩니다.

[화면과 그래프 읽기](docs/media/carla/README.md) · [실시간 주행·보호 시험](deploy/m13-24-active-endurance.md)

## 시작하기

Linux에서 C++17 컴파일러, CMake 3.20 이상, Make, Python 3.10 이상, GoogleTest 1.11.0을 준비합니다. 기본 테스트와 EV 전원 예제에는 CARLA나 Jetson이 필요하지 않습니다. 저장소 루트에서 실행하세요.

```sh
cmake --preset host-test
cmake --build build/host-test --parallel 4
ctest --test-dir build/host-test --output-on-failure -j 3
./build/host-test/actuator_demo ev-power normal
```

예제 출력의 `phase`, `bus_v`, `actual_nm`으로 전원 상태, 버스 전압, 실제 구동 토크를 확인합니다.

- [코드와 예제 따라가기](docs/learning/README.md) · [개발 환경과 검증 정책](docs/development-guide.md)
- [CARLA 실행](docs/carla-guide.md) · [영상 인지 실행](docs/perception-guide.md) · [Orin NX 배포](deploy/README.md)
- [시험과 요구사항 추적](docs/test-plan/README.md) · [대용량 원본과 Git LFS 복원](docs/test-plan/artifact-storage.md)
