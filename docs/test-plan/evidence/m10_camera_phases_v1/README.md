# M10 2K 카메라 전달 시간

2026-11-27. **2K 카메라의 틱 응답 후 대기는 중앙값 31.11ms였다.** 관찰용 창을 축소한 비교에서 중앙값 차이는 0.13ms였고 native 제어기는 실행 기한 초과로 보호 모드에 들어갔다. 기본 창 설정을 유지한다.

| Host 30초 관측 | 기본 창 856×640 | 축소 창 320×180 |
| --- | ---: | ---: |
| 수신 / 장면과 연결된 영상 / 검출 완료 | 283 / 279 / 277 | 283 / 279 / 278 |
| 틱 응답 → 콜백 중앙값 / p95 | 31.11 / 34.33ms | 30.98 / 33.90ms |
| 장면 취득 → 최종 검출 중앙값 / p95 | 102.41 / 113.10ms | 102.25 / 112.93ms |
| 장면 취득 → 첫 native 조회 시각 p95¹ | 124.46ms | 124.50ms |
| 100ms 안에 완성된 검출 | 105/277장 | 78/278장 |
| 전송 지연 0 가정 시 기한 내 조회 | 59/1,500회 | 28/1,500회 |
| 물리 기록 / 보호가 적용된 기록 | 6,000 / 0 | 6,000 / 4,554 |
| 물리 기록 재생 / 동시 실행 판정 | 일치 / 진단 범위 통과 | 불일치 / 실패 |

¹ 실제 제어기 조회 시각에 가장 최근 완성된 검출을 연결했다. 두 실행 모두 인지 결과 발행과 실제 제어 수용은 0건이다. 각 실행의 마지막 검출에는 측정 범위 안의 후속 조회가 없었다. 모델과 카메라 보정의 해시가 일치했고 센서 해상도는 모두 2560×1536이었다. 기존 891장 품질 결과는 동일한 모델의 이전 평가다. 이번 두 실행은 새 정답 품질 평가에 사용하지 않았다. [기본 창 타이밍](standard/timing.json) · [축소 창 타이밍](small-window/timing.json) · [891장 품질](../m10_quality_pipeline_v4/batch-quality.json)

### 카메라 대기의 구성

| 틱 응답 이후에 남은 구간 | 기본 창 중앙값 | 기본 창 p95 | 축소 창 중앙값 |
| --- | ---: | ---: | ---: |
| 캡처 요청 후 렌더 스레드가 영상 읽기를 시작할 때까지 | 10.54ms | 12.70ms | 10.67ms |
| 복사 명령 등록 | 0.66ms | 0.77ms | 0.66ms |
| RHI 플러시 | 3.71ms | 5.40ms | 3.69ms |
| GPU 쿼리 응답 대기 | 6.58ms | 6.67ms | 6.56ms |
| 읽기 버퍼 복사·직렬화 등 송신 준비 | 1.15ms | 1.26ms | 1.14ms |
| 스트림 송신 요청 → Python 콜백 | 8.14ms | 10.06ms | 8.00ms |

기본 창에서 작업 스레드 배정, 펜스 대기, 버퍼 잠금은 각각 p95 0.04ms 미만이었다. 기본 창의 검출 처리 자체는 중앙값 63.53ms, p95 72.76ms였다. 프레임별 송신 요청부터 콜백까지의 시간 전부를 빼고 이후 처리 시간과 조회 일정을 고정해도, 최초 조회까지 p95는 **118.86ms**로 계산된다. 100ms 목표를 위해서는 렌더 또는 검출 구간도 단축해야 한다. [기본 창 구간 통계](standard/camera-summary.json) · [축소 창 구간 통계](small-window/camera-summary.json) · [가정 계산](check.py)

### 축소 창 후보의 보호 진입

native 시작 7.234초에 실행 감시기가 기한 위반을 검출한 뒤 보호가 적용됐다. 첫 누락 주기인 3614번에서 BMS는 예정 시각보다 1.825ms 뒤 시작해 2.341ms 뒤 끝났다. 바로 이어진 Power와 CentralIngress는 이미 다음 2ms 주기로 배정됐다. 감시기는 앞 주기의 4ms 기한이 지났을 때 두 작업의 누락을 기록했다. 실제 시각을 기존 C++ 감시기에 다시 입력해 두 누락을 재현했다. 전체 물리 감사는 누락 슬롯 22개, 물리 처리 중 입력 만료 0개였다. [최초 사건 원본 시각](small-window/first-fault.json) · [물리 감사](small-window/physical-audit.json) · [감시기 재현](watch_replay.cpp) · [전체 재생 차이](small-window/physical-replay.json)

기본 창과 축소 창을 각각 한 번 실행했다. 창 크기와 누락 사이의 인과관계는 이 비교로 판정할 수 없다. 보호 전의 같은 7.234초 구간으로 제한하면 틱 응답 후 콜백 p95는 기본 창 36.41ms(67장), 축소 창 36.85ms(66장)였다. 이후의 전체 구간 비교에는 서로 다른 차량 상태가 포함된다. 다음 시험은 기본 창에서 native 처리 시작이 밀린 구간을 확인하고 같은 보호·기한 기준으로 검증한다. [기본 창 감사](standard/paired-audit.json) · [축소 창 감사](small-window/paired-audit.json)

## 측정 방법

프레임마다 CARLA가 영상 헤더에 기록하는 번호로 서버 계측, 렌더러 틱, Python 카메라 콜백을 연결했다. 시계는 한 Linux 호스트의 `CLOCK_MONOTONIC`이다. 클라이언트의 틱 응답 시각은 `world.tick()`과 같은 프레임의 `get_snapshot()`이 모두 끝난 직후다. 렌더링과 틱 호출이 겹치므로 각 구간에서 **응답 이후부터 콜백 진입까지 겹친 시간**만 따로 계산했다. 중앙값과 p95는 각 구간별 통계다. 개별 프레임에서만 구간 길이의 합이 해당 프레임의 응답 후 대기와 일치한다.

- 캡처 요청부터 읽기 시작까지는 장면 렌더 요청과 렌더 스레드 대기를 포함한다.
- 복사 명령 등록과 RHI 플러시, GPU 쿼리 대기, 작업 스레드 배정, 펜스 대기, 읽기 버퍼 잠금을 각각 CPU 쪽에서 계측했다. 쿼리 대기에는 앞서 제출한 렌더링 작업이 들어갈 수 있다. GPU 복사 엔진의 단독 실행 시간은 별도 계측이 필요하다.
- 버퍼 잠금 직후부터 송신 요청까지는 CPU 복사와 직렬화를 포함한다. 송신 요청부터 콜백까지는 CARLA 스트림 대기열, 로컬 TCP, SDK 수신과 Python 진입을 포함한다.

[서버 빌드](../../../../tools/carla/m10_camera_phases/build.py) · [프레임 결합 및 통계](../../../../tools/m10_camera_phase_report.py) · [직전 배치 시험](../m10_quality_pipeline_v4/README.md)

## 재현

아래 예시는 이전 비교 시험과 같은 로컬 CARLA 0.9.16, UE 4.26, RTX 3090, 검증된 자산 캐시 및 전원 복원 도구를 사용한다. 빌드와 시험에는 새 출력 디렉터리가 필요하다. [빌드 입력 및 산출물 해시](module-manifest.json.gz) · [첫 실행 시점의 소스](first-run-sources.zip)

```bash
python3 tools/carla/m10_camera_phases/build.py \
  --parent build/m10-gc-feedback-v1/visual-tags-build-01/manifest.json \
  --engine /d/shin/stratadrive-tools/UnrealEngine_4.26 \
  --output build/m10-camera-phases-repeat/module

build/m10-perception/cuda-venv/bin/python tools/m10_quality_shadow_trial.py \
  m10-quality-shadow-phases-repeat --quality-views 0 1 3 5 7 9 --fitted-views \
  --reuse-view-outputs --batch-views --renderer-max-fps 120 \
  --camera-phase-build build/m10-camera-phases-repeat/module

python3 tools/m10_camera_phase_report.py \
  /tmp/stratadrive-m10-quality-shadow-phases-repeat build/m10-camera-phases-repeat/report
```

관찰용 창을 줄이는 비교 실행은 새 시험 이름을 사용하고 실행기에 `--small-renderer-window`를 추가한다. 엔진이 같은 프레임의 로그를 두 번 출력하는 경우 프레임 번호와 모든 측정 시각이 같은 기록만 합친다. 같은 프레임 번호에서 측정 시각이 다르면 검증을 중단한다.

원본 보관 파일로 두 실행을 재검증하고 첫 누락을 C++로 재현하는 명령은 `python3 docs/test-plan/evidence/m10_camera_phases_v1/check.py`다. 보관 파일 목록, 해시, 전원·자산 복원 기록은 각 실행에 첨부했다. [기본 창 보관 기록](standard/retention.json) · [축소 창 보관 기록](small-window/retention.json)
