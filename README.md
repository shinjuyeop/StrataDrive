# StrataDrive

CARLA와 Jetson Orin NX를 연결해 **자율주행 소프트웨어의 판단이 차량에 어떻게 반영되는지** 검증합니다.

[시작하기](#시작하기) · [시스템 구성](docs/architecture/README.md) · [검증](docs/project-status.md) · [문서](docs/README.md)

<p align="center">
  <a href="docs/media/carla/README.md#네-가지-제동-상황">
    <img src="docs/media/carla/s01-preview.webp" width="640" alt="CARLA 전방 카메라 확대 화면. 보행자를 감지한 차량이 20km/h에서 감속해 정차한다. 네 가지 제동 상황 해설로 이동">
  </a>
</p>

보행자가 차로에 들어오자 20km/h로 달리던 차가 **6.2초 만에 멈췄습니다**. Host PC에서 실행한 기능 시험의 전방 화면을 확대했습니다. 시간은 시뮬레이션 기준입니다.

[MP4 다운로드 (36.5초)](https://raw.githubusercontent.com/shinjuyeop/StrataDrive/refs/heads/main/docs/media/carla/s01-demo.mp4) · [네 장면 해설](docs/media/carla/README.md#네-가지-제동-상황)

## 제어 명령 전달 과정

[![Host의 CARLA와 Orin NX의 Central, 두 Zone, 다섯 가상 ECU 사이의 명령과 응답 경로](docs/media/ecu-path.svg)](docs/architecture/README.md#하위-ecu의-역할)

Host PC는 센서 데이터를 만들고 전기차의 움직임과 에너지 사용량을 계산합니다. Jetson Orin NX는 영상 인지, 위치 추정, 주행 계획, 차량 제어와 가상 ECU를 실행합니다. 양쪽 기록을 같은 물리 프레임에 연결해 명령이 언제 적용됐는지 확인합니다.

앞차가 속도를 줄이면 [Central](central/control_allocation/)이 필요한 제동력을 계산합니다. 배터리가 받아들일 수 있는 전력과 모터 한도에 맞춰 회생제동을 배분하고, 나머지는 마찰제동으로 채웁니다. [두 Zone](zone/)을 거쳐 명령을 받은 [하위 ECU](vecu/)는 센서로 확인한 토크와 제동압을 돌려보냅니다.

학습 기반 계획(Learned)이 늦어지면 유효한 규칙 기반 계획(Classical)이 제어를 이어받을 수 있습니다. [곡선 주행 중 약 123ms 만에 Learned로 복귀한 사례](docs/media/carla/README.md#실시간-주행-중-계획-전환)와 [입력의 유효 시간이 지나 보호 제동으로 전환한 사례](docs/media/carla/README.md#계획-복귀와-보호-정차-비교)를 비교할 수 있습니다.

## 실시간 선행차 추종

[![두 차량의 속도와 차간 거리. 10초 추종 후 앞차가 감속하고 자차가 8.347m를 남겨 정차한 실시간 기록](docs/media/carla/w14nf.svg)](docs/media/carla/README.md#20kmh-분산-실시간-주행)

자차는 20km/h까지 가속한 뒤 앞차의 속도인 12.96km/h에 맞춰 **10초간 추종**했습니다. 앞차가 감속하자 정상 제동으로 멈췄고 두 차량 사이에 **8.347m**가 남았습니다. [이 회차](deploy/m14-1-wall-control.md)는 4ms 실행 기한 검사와 종료 확인을 통과했습니다. 후속 두 회차는 보호 제동으로 끝나 반복 재현은 과제로 남아 있습니다.

## 검증 범위

모든 결과는 소프트웨어 기반 시뮬레이션(SIL)에서 얻었습니다. **기능 시험**은 시뮬레이션 시계로 판단과 물리 응답을 확인합니다. **실시간 시험**은 실제 경과 시간 안에 제어와 감시가 끝나는지도 검사합니다.

| 시험 | 확인한 결과 | 한계 |
| --- | --- | --- |
| [저속 곡선 주행](docs/project-status.md#m13-저속-실시간-주행) | 0.5m/s로 5분 제어 후 정상 정차 | 15분 주행은 엄격한 감시 기준 미통과 |
| [장애물 대응](docs/media/carla/README.md#20kmh-분산-실시간-주행) | 정지 차량 앞 6.15m에 정차. 횡단 보행자의 차로 점유 중 종방향 간격 11.41m 이상 | 20km/h 직선의 개별 실시간 시험 |
| [속도별 직선 주행](deploy/m14-results.md) | 분산 기능 시험에서 20·40·60km/h 통과 | 실시간 20km/h 통과, 40km/h 미통과, 60km/h 미진입 |

[단계별 판정과 근거](docs/project-status.md#단계별-현재-판정) · [요구사항과 시험 연결](docs/test-plan/requirements-traceability.md) · [남은 과제](docs/roadmap.md)

## 시작하기

Linux에서 C++17 컴파일러, CMake 3.20 이상, Make, Python 3.10 이상, GoogleTest 1.11.0을 준비합니다. 기본 시험과 전원 예제는 CARLA와 Jetson 없이 실행할 수 있습니다.

처음 실행할 때는 [Host 시험용 최소 체크아웃](docs/development-guide.md#host-시험용-최소-체크아웃)을 권장합니다. 소스를 받은 뒤 저장소 루트에서 실행하세요.

```sh
cmake --preset host-test
cmake --build --preset host-test
./build/host-test/actuator_demo ev-power normal
ctest --preset host-test
```

전원 예제에서 `phase`는 구동 준비와 전원 차단 단계, `bus_v`는 버스 전압, `actual_nm`은 실제 구동 토크를 보여줍니다.

[코드 따라가기](docs/learning/README.md) · [Python 회귀시험](docs/development-guide.md#python-오프라인-회귀시험) · [CARLA 실행](docs/carla-guide.md) · [영상 인지](docs/perception-guide.md) · [Orin NX 배포](deploy/README.md) · [시험 원본 복원](docs/test-plan/artifact-storage.md)
