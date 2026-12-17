# StrataDrive

**카메라에 보행자가 나타난 순간부터 바퀴에 제동력이 걸릴 때까지**, 자율주행 소프트웨어의 판단과 차량의 응답을 CARLA에서 추적합니다.

Jetson Orin NX에서 영상 인지, 주행 계획, 차량 제어와 가상 ECU를 실행합니다. Host PC가 센서를 생성하고 전기차의 움직임과 에너지 사용량을 계산합니다. 두 장치의 기록을 같은 주행과 프레임에 연결해 명령이 제때 적용됐는지 확인합니다.

[시작하기](#시작하기) · [시스템 구성](docs/architecture/README.md) · [주행 영상](docs/media/carla/) · [검증 결과](docs/project-status.md) · [문서 안내](docs/README.md)

<p align="center">
  <a href="docs/media/carla/s01-demo.mp4?raw=1"><img src="docs/media/carla/s01-preview.webp" width="720" alt="CARLA 전방 카메라에서 횡단 보행자를 검출하고 차가 정지할 때까지의 속도 변화"></a>
</p>

**[네 가지 주행 장면 보기 · MP4 36.5초](docs/media/carla/s01-demo.mp4?raw=1)** · 횡단 보행자, 정지 차량, 선행차 감속, 카메라 입력 상실을 차례로 보여줍니다. 시뮬레이션 시간으로 실행한 네 시험의 원본 영상에 검출 결과와 차속을 표시했습니다.

## 제어 명령이 전달되는 과정

[![Host의 CARLA와 Orin NX의 Central, 두 Zone, 다섯 가상 ECU 사이의 명령과 응답 경로](docs/media/ecu-path.svg)](docs/architecture/README.md#하위-ecu의-역할)

앞차가 속도를 줄이면 [Central](central/control_allocation/)이 필요한 제동력을 계산합니다. 배터리가 받아들일 수 있는 전력과 모터 한도에 맞춰 회생제동을 배분하고, 나머지는 마찰제동으로 채웁니다. [두 Zone](zone/)을 거쳐 명령을 받은 [하위 ECU](vecu/)는 센서로 확인한 토크와 제동압을 돌려보냅니다.

## 검증 범위

| 시험 | 확인한 동작 | 남은 한계 |
| --- | --- | --- |
| [분산 실시간 주행](deploy/m14-1-wall20.md) | 20km/h 직선에서 10.20초 정속 제어 후 정상 정차 | 한 노선의 Classical 계획으로 검증 |
| [장애물 대응](docs/media/carla/README.md#20kmh-분산-실시간-주행) | 정지 차량 앞 6.15m에 정차. 횡단 보행자의 차로 점유 중 종방향 간격 11.41m 이상 | [선행차 추종 기록](docs/media/carla/wall20-follow.mp4?raw=1)은 엄격한 실시간 판정 미통과 |
| [속도 확대](deploy/m14-results.md) | 시뮬레이션 시간으로 20·40·60km/h 직선 주행 | 40km/h 실시간 시험 미통과, 60km/h 실시간 시험 보류 |

모든 결과는 소프트웨어 기반 시뮬레이션(SIL)에서 얻었습니다. [시험별 조건과 판정](docs/project-status.md)과 [남은 과제](docs/roadmap.md)를 함께 공개합니다.

## 실시간 주행 중 계획이 늦어지면

[0.5m/s 곡선 주행 기록](docs/media/carla/README.md#실시간-주행-중-계획-전환)에서 학습 기반 계획(Learned)이 늦어지자 유효한 규칙 기반 계획(Classical)이 제어를 이어받았습니다. 약 123ms 뒤 Learned로 복귀했습니다. [계획 복귀와 보호 정차 비교](docs/media/carla/README.md#계획-복귀와-보호-정차-비교)에서 두 상황의 속도 변화를 볼 수 있습니다.

## 시작하기

Linux에서 C++17 컴파일러, CMake 3.20 이상, Make, Python 3.10 이상, GoogleTest 1.11.0을 준비합니다. 기본 시험과 전원 예제는 CARLA와 Jetson 없이 실행할 수 있습니다.

```sh
cmake --preset host-test
cmake --build build/host-test --parallel 2
./build/host-test/actuator_demo ev-power normal
ctest --test-dir build/host-test --output-on-failure -j 1
```

전원 예제에서 `phase`로 구동 준비와 전원 차단 순서를, `bus_v`와 `actual_nm`으로 버스 전압과 실제 구동 토크를 확인하세요.

[코드 따라가기](docs/learning/README.md) · [개발 환경](docs/development-guide.md) · [CARLA 실행](docs/carla-guide.md) · [영상 인지](docs/perception-guide.md) · [Orin NX 배포](deploy/README.md) · [시험 원본 복원](docs/test-plan/artifact-storage.md)
