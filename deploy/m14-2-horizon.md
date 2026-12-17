# 40km/h 직선의 분산 실시간 시험

**미통과.** [동기식 기능 시험](m14-2-distributed.md)과 같은 Town06_Opt의 460m 직선에서 물리와 제어를 10ms마다 실행했다. 가장 오래 주행한 회차에서도 최고 속도는 14.07km/h였다. 보호 전환 없이 40km/h 정속 10초와 정상 제동을 잇는 구간은 없었다.

[실행별 수치와 해시](m14-2-horizon.json) · [원본 대조 도구](m12_2r/measure_horizon.py) · [속도별 시험 조건](../docs/test-plan/m14-speed-protocol.md)

## 처리 경로와 지연

기존 960×576 깊이 영상을 확대하면 먼 거리에서 새로운 지면 표본을 얻을 수 없다. 2,560×1,536 RGB와 깊이 영상을 동시에 촬영하고, RGB만 [수평선 중심 변환](m14-foveated.md)으로 960×576에 담아 Orin NX의 D-FINE Nano에 보냈다. 검출 상자를 원본 좌표로 복원하고 깊이 15,728,640바이트 전체를 검증했다. 위치가 준비된 기능 시험 원본 9장에서는 장면당 지면 표본 702개를 모두 확인했다. 위치가 없던 첫 장은 거부했다.

아래 지연은 Host의 물리 상태 취득 완료부터 첫 송신 또는 Orin의 장면 응답 확인까지 측정한 p95다. 영상 수에는 보호 전환 뒤 정지한 구간도 포함된다. 각 회차의 속도와 영상 내용이 달라 전송 변경만의 효과를 분리할 수 없다.

| 회차 | 변경 | 영상 쌍 | 첫 송신 | 응답 확인 | 제어 요청 | 최고 속도 | 물리 주기 누락 |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| w14ob | 2K 원본 깊이 | 1,136 | 62.76ms | 122.66ms | 0 | 0 | 28 |
| w14oc | 감속 계약 수정, 공유 메모리에 직접 복원 | 1,141 | 61.11ms | 124.57ms | 324 | 5.09km/h | 11 |
| w14od | 깊이 4분할과 순서대로 해시 확인 | 1,142 | 51.29ms | 108.12ms | 262 | 3.90km/h | 30 |
| w14oe | 촬영 주기 70→60ms | 1,330 | 55.19ms | 110.08ms | 334 | 5.21km/h | 24 |
| w14of | 70ms로 복귀, 준비된 RGB부터 전송 | 1,142 | 43.38ms | 99.77ms | 0 | 0 | 25 |
| w14oh | CARLA 서버에 물리 코어 네 개 지정 | 1,142 | 46.83ms | 107.09ms | 841 | 14.07km/h | 0 |

7,033쌍 모두 송신·수신 프레임, 원본 시각, 검출기용 RGB와 원본 깊이 해시가 일치했다. Host의 100ms 내 객체 보고와 계획에 사용 가능한 장면은 별도로 집계한다. 장면의 최대 수명은 원본 촬영부터 200ms이고 계획은 최대 80ms이며 장면보다 오래 유지할 수 없다. w14of에서는 객체 보고 1,096건이 100ms 안에 도착했어도 물리 적용에 필요한 권한을 확보하지 못했다.

## 보호 전환의 근거

- w14ob에서 계획 33개가 모두 거부됐다. 40km/h 계획의 감속 가정 1.5m/s²가 저속 수신부의 상한 1m/s²를 넘었다. 전용 프로필에서만 1.5m/s²를 허용했다. 가용 제동력과 하중의 재검증, Learned 거부, 속도와 만료 검사는 유지했다.
- w14oc의 123번째 결정은 기존 권한이 끝나고 약 6.7ms 뒤에 나왔다. w14od에서는 상위 요청 갱신 후에도 물리 구간 안에 기존 명령이 만료됐다. w14oe는 촬영 주기를 줄였어도 다음 결정부터 기존 권한 만료까지 약 3.4ms만 남았다.
- w14oh는 8,000개 물리 구간 중 864개에서 Classical을 적용했고 6,882개에서 보호를 적용했다. 장면 1304, 자세 1316에서 원래 계획 시점부터 네이티브 입력 제출까지 10.259ms, 결정까지 11.098ms가 걸렸다. 10ms 기한 초과 후 정상 권한이 회수됐다. 다음 분석 대상은 입력 결합 시 잠금 대기와 Orin의 깊이 복원 작업이 계획 처리와 겹치는 구간이다.
- w14oa는 새 카메라 프로필의 계획 조회가 누락됐고 w14og는 차량 생성 전 별도 카메라로 렌더링을 준비하다 CARLA가 응답을 멈췄다. 두 회차를 전송 비교에서 제외하고 원본을 보관했다.

Host의 1초 간격 표본에서 w14ob~w14of는 모든 CPU가 약 800MHz로 떨어진 시기에 깊이 렌더링 지연이 함께 나타났다. w14of에서는 이 시점에 구동 전 보호로 전환했다. 다른 회차에서는 보호 전환보다 늦게 발생했다. 공통 원인으로 단정할 수 없다. w14oh는 서버 기동과 물리 종료 후 CPU 패키지 온도가 100°C에 닿았고 초기 파일 검색도 겹쳤다. 동일 부하에서의 코어 지정 효과는 미확인이다. 시스템 전력·클록 설정은 유지했다.

### 계획 기한과 Host 온도

![Orin의 285번째 계획이 10ms 기한을 초과했다. Host 측 권한 회수 전후 20초간 열 제한 횟수는 증가하지 않았다.](../docs/media/carla/horizon40.svg)

위 그래프의 가로축은 Orin 계획 순번이다. 첫 284회의 입력 제출 p95는 3.747ms, 결정 p95는 4.619ms였다. 285번째는 제출 전에 이미 10ms를 초과했다. 286번째 결정은 기한 안에 끝났지만 정상 권한이 회복되지 않았다.

아래 그래프의 0초는 Host가 1318번 프레임 뒤에 처음으로 NX 권한 상실을 기록한 시각이다. 전후 10초씩 약 0.4초 간격 표본 50개에서 CPU 패키지는 79~96°C였다. 이 구간에서 열 제한 누적 횟수는 증가하지 않았다. 가장 가까운 100°C 표본은 18.44초 전과 71.61초 후였다. 주행 전후의 열 문제와 이번 기한 초과를 직접 연결할 근거가 없다. 서로 다른 장치의 단조 시각은 직접 빼지 않았다.

[그래프 생성기](m12_2r/plot_horizon_deadline.py)는 원본 로그 3개의 SHA-256을 SVG에 넣는다. 아래 재현 절차의 `root`를 지정하고 저장소 루트에서 `python3 deploy/m12_2r/plot_horizon_deadline.py "$root/w14oh" | cmp - docs/media/carla/horizon40.svg`로 확인한다.

## 같은 자세를 두 번 조회하는 경우

w14oh의 1316번 자세는 먼저 도착한 센서 정보로 한 차례 조회했지만 Plant 수신 기록이 없어 결합하지 못했다. 2.39ms 뒤에 수신 기록이 도착했다. 저장해 둔 자세를 보낸 뒤 Classical이 다시 조회했다. 해당 슬롯의 10.259ms에는 입력 결합과 직렬화도 포함된다. 그 사이 새 장면을 처리했는지, 잠금이나 CPU 대기에서 얼마를 썼는지는 기존 로그로 분리할 수 없다.

실험 옵션 `--reuse`는 잠금 안에서 입력이 바뀌지 않은 경우에만 원본 시각의 자세와 장면을 재사용한다. 새 위치 정보, 중복 입력, 영상 도착과 입력 누락은 저장한 결과를 폐기한다. Plant 수신, 장면 승인, 가용 힘과 만료는 매번 다시 확인한다. 10ms 기한과 기준 시각은 유지한다. 시간 기록을 켜면 `classical_preparation`에 조회 전후의 벽시계와 스레드 CPU 시각을 남긴다. 자세와 계획이 한 번에 결합되는 경로는 기존 슬롯부터 계산한다.

[저장 입력 재생 결과](m14-2-lookup.json)에서 각 장치의 441개 조회는 재사용 전후 모두 일치했다. Host와 Orin의 프레임, 시각, 장면도 모두 같았다. 자세 상태와 공분산의 장치 간 최대 절댓값 차이는 각각 1.91×10⁻¹⁷, 4.34×10⁻¹⁹였다.

| 동일 입력의 두 번째 조회 | 매번 조회 p95 | 유효한 결과 재사용 p95 |
| --- | ---: | ---: |
| Host | 102.769µs | 3.644µs |
| Orin NX | 229.801µs | 12.768µs |

40km/h 기능 시험 `forty-i`의 처음 636개 위치 입력과 빈 도로 깊이 영상 64개를 사용했다. 기하 검사용으로 두 콜백 중 늦은 시각을 사용하고 원본 상태 결합 시각을 유지했다. 45개 영상이 승인됐고, 현재 자세와 촬영 자세 및 장면이 모두 있는 표본에서 매번 먼저 한 번 조회한 다음 두 방법의 실행 순서를 번갈아 바꿨다. 첫 조회와 영상 처리는 이 수치에 들어가지 않는다. 추론, 네트워크, 다른 작업과의 경합, 제어와 물리 응답이 없는 재생이므로 **기한 초과 해소 여부는 미확인**이다.

별도의 공유 메모리 검사에서 잘못된 영상 식별자를 거부한 뒤에도 복원 식별자가 남는 경우를 재현했다. 수정한 옵션은 예외와 거부를 포함해 매 시도 후 식별자를 지운다. 잘못된 해시·순번·프레임·시각과 재사용 시도를 거부했다. 기본 복사 방식용 시험을 그대로 실행하면 깊이 입력 방식이 달라 한 건이 실패한다. 해당 검사를 실제 4분할 복원 방식으로 대체한 41개와 프로필 자체 5개 검사를 양쪽에서 통과했다.

## 재현

아래의 독립 소스 트리는 w14of 기준이다. 기존 20km/h 프로필과 기본 빌드에 영향을 주지 않는다. 두 장치의 92개 회귀 검사를 통과했으며 세 가지 잘못된 설정과 압축 입력 손상, 잘린 영상, 잘못된 순서 및 프레임을 별도로 시험했다.

```bash
work=$(mktemp -d)
bash deploy/m12_2r/profiles/prepare_s01_horizon.sh "$work/src"
g++ -std=c++17 -O3 -fPIC -shared -DSTRATA_CAMERA_WIDTH=2560 -DSTRATA_CAMERA_HEIGHT=384 \
  "$work/src/deploy/m12_zstd.cpp" -lzstd -o "$work/zstd-q.so"
root=/e/stratadrive-m141lead/night/long/high/horizon
(cd "$work/src" && sha256sum --check --quiet "$root/seventh/source.sha")
python3 deploy/m12_2r/measure_horizon.py "$root"/w14o{b,c,d,e,f,h} | cmp - deploy/m14-2-horizon.json
```

마지막 두 검사는 원본 저장소가 있어야 한다. 실제 빌드와 실행에는 이 저장소의 양쪽 장치 설정, CARLA 0.9.16과 UE4 빌드, 기존 Orin 모델과 의존성이 필요하다. 서버의 별도 모듈은 `build_endurance.py`에 `--wall-camera --wall-camera-2k --wall-engine-timing --wall-render-lead`를 사용했다. Orin과 Host는 각각 해당 아키텍처의 4분할 라이브러리를 `STRATADRIVE_M14_DEPTH_CODEC`로 지정한다. 전용 헤더로 RGB와 깊이의 순번·프레임·시각을 다시 검사한다. 측정 후 서버와 두 엔진 파일의 지문이 기존 값과 일치했다.

### 조회 재사용 재현

장치별로 아래 명령을 실행한다. `metric`은 해당 장치용 프로필의 `m11_metric_replay`다. `trial`은 원본 `forty-i/trial` 또는 같은 설정 파일과 첫 64쌍의 메타데이터·깊이 영상, 첫 636개 위치 기록이 있는 디렉터리다. `name`에는 각각 `host`와 `nx`를 사용한다. 4분할 코덱은 위와 같이 해당 장치에서 빌드한다.

```bash
p=deploy/m12_2r
bash "$p/profiles/prepare_s01_horizon.sh" "$work/lookup" --reuse
export PYTHONPATH="$work/lookup/$p:$work/lookup/deploy:$work/lookup/tests/integration/carla:$work/lookup:$work/lookup/tests/integration/perception"
export STRATADRIVE_M14_DEPTH_CODEC="$work/zstd-q.so"
mkdir "$work/driver"
cp "$p/benchmark_horizon_lookup.py" "$p/test_live_planning.py" "$p/profiles/check_horizon_lookup.py" "$work/driver/"
python3 -m unittest discover -s "$work/lookup/$p" -p test_live_planning.py
python3 "$work/driver/check_horizon_lookup.py"
python3 "$work/driver/benchmark_horizon_lookup.py" "$trial" "$metric" --trace "$name.raw" > "$name.json"
```

두 장치의 원본 출력과 요약을 한 곳에 모아 `python3 deploy/m12_2r/compare_horizon_lookup.py host nx`로 비교한다. 재생 도구는 생성한 프로필의 `nx_metric_shadow`를 사용해야 한다. 지연은 실행할 때마다 달라진다.
