# 40km/h 직선의 분산 실시간 시험

**미통과.** [동기식 기능 시험](m14-2-distributed.md)과 같은 Town06_Opt의 460m 직선에서 물리와 제어를 10ms마다 실행했다. [후속 시험](#실시간-갱신과-영상-변환-후속-시험)까지 포함한 최고 속도는 39.29km/h였다. 보호 전환 없이 40km/h 정속 10초와 정상 제동을 잇는 구간은 없었다.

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

### 계획 입력 준비 계측

`--reuse`에서 `STRATADRIVE_M13_POSE_TIMING=1`을 켜면 두 입력이 처음부터 결합된 경우에도 첫 조회의 잠금 요청과 획득, 네이티브 응답을 기록한다. 이전에는 이 경로의 조회가 끝난 뒤에 계측을 시작했다. 처음 조회한 자세가 교체되면 그 표본을 폐기하고 새 결합의 원래 시점부터 계산한다. 제출 기준 시각과 10ms 기한은 그대로 유지한다.

[입력 준비 분석기](m12_2r/audit_horizon_preparation.py)는 순서가 바뀐 시각, 누락된 잠금 구간과 잘못된 결합을 거부한다. 계획 시점부터 제출까지의 시간은 `slot_to_submit_ms`, 잠금 대기는 `stages_ms.locked`, 해당 구간의 스레드 CPU 시간은 `stage_cpu_ms.locked`에서 확인한다. 실행 대기열은 Orin의 계획 프로세스에 `STRATADRIVE_M13_READER_SCHEDSTAT=1`을 명시할 때만 추가한다. 이 계측은 /proc 읽기 부하를 동반한다. 해당 값이 없으면 0ms로 가정하지 않는다.

두 장치에서 각각 저장 입력 636건으로 최초 및 반복 조회 총 1,518건을 검사했다. 새로 읽은 1,077건과 재사용 441건을 구분했고, 기존 441개 유효 장면의 장치별 출력 해시도 유지됐다. 보관 입력으로 조회를 따로 호출한 검사이므로 실제 통신 중 잠금 대기는 측정하지 않았다. 생성한 트리와 분석기의 회귀 검사 64개를 양쪽에서 통과했다. 기존 주행에는 새 필드가 없어 이 분석을 소급 적용할 수 없다.

## 영상 준비와 계획 입력의 경합

w14oh에서 다음 영상 1311의 입력 준비는 285번째 계획 시점으로부터 0.245~0.298ms 뒤 시작해 11.940ms 걸렸다. 이때 사용한 장면은 1304였다. 1311의 검출·깊이 결합 결과는 해당 결정 후에 도착했다.

Orin의 같은 단조 시계에서 RGB 준비 완료를 입력 준비 시작의 하한으로 잡았다. 추론 종료 기록에서 추론 내부의 총 소요 시간을 뺀 값이 상한이다. 이 범위 어느 시점을 시작으로 잡아도 계획 시점부터 네이티브 제출까지의 구간과 겹치면 중첩으로 분류했다.

| w14oh 입력 준비 | 계획 수 | 제출 p50 | 제출 p95 | 제출 최대 |
| --- | ---: | ---: | ---: | ---: |
| 중첩 | 76 | 2.076ms | 4.782ms | 10.259ms |
| 분리 | 209 | 1.080ms | 2.906ms | 7.573ms |
| 경계 불확실 | 1 | 2.002ms | 2.002ms | 2.002ms |

제출 시간이 길수록 중첩으로 분류될 가능성도 커진다. 이 차이만으로 영상 처리가 지연의 원인이라고 판단할 수 없다. [원본 6회와 재생 결과](m14-2-contention.json)에 회차별 분포와 비교에 쓴 영상의 해시를 남겼다.

### Orin 단독 재생

[별도의 계획 입력](m14-obstacle-replay.md)에서 정지 차량과 급감속 선행차를 각각 50ms 간격으로 60회 재생했다. 같은 장치에서 w14oh에 남긴 여섯 쌍을 순환하며 70ms마다 960×576 RGB 검출과 2K 깊이 복원·무결성 확인을 43회 수행했다. 매회 추론 10번을 먼저 실행했다. 표의 결정 지연은 재생 예정 시각부터 네이티브 결정까지다.

| 비교 | 실행 설정 | 결정 p95 | 결정 최대 | 같은 묶음의 기본값보다 최대 지연이 큰 횟수 |
| --- | --- | ---: | ---: | ---: |
| 동시 지정 | 기본 | 1.825ms | 2.217ms | — |
| 동시 지정 | 아래 세 변경을 모두 적용 | 3.195ms | 6.203ms | 10/12 |
| 개별 지정 | 기본 | 1.830ms | 2.126ms | — |
| 개별 지정 | 카메라에서 CPU 3 제외 | 1.806ms | 2.228ms | 3/8 |
| 개별 지정 | 네이티브 계획기를 CPU 2, 7로 제한 | 1.837ms | 4.914ms | 7/8 |
| 개별 지정 | 입력 스레드를 CPU 3으로 제한 | 1.830ms | 4.369ms | 6/8 |
| 프로세스 | 같은 Python 프로세스의 스레드 | 1.848ms | 2.569ms | — |
| 프로세스 | 영상 처리만 별도 프로세스 | 1.870ms | 5.754ms | 6/12 |

기본값은 CPU 0~7을 모두 허용한다. 동시 지정과 프로세스 비교는 영상의 첫 예정 시각을 첫 계획보다 0.25ms 뒤, 2.5ms 앞, 2.5ms 뒤로 바꾸며 각 경우에 두 실행 순서를 모두 사용했다. 개별 지정은 0.25ms 뒤로 고정하고 조건별 순서를 균형 있게 교대했다.

80회, 계획 4,800건에서 10ms 기한 초과는 없었고 각 실행에서 주행 59회와 마지막 정차 선택이 일치했다. 영상 처리 3,440건의 검출 결과는 같은 프레임끼리 같았다. 코어를 동시에 지정하면 제출부터 수신까지 p95가 0.922ms에서 2.348ms로 늘었다. 프로세스를 분리해도 일관된 개선은 없었다. **기본 배치를 유지한다.**

두 입력은 독립적으로 재생했다. 검출 결과를 계획에 연결하지 않았고 실제 전송, RGB 복원, 위치·장면 결합, ECU 부하와 물리 반영은 포함하지 않았다. 원래의 제출 지연을 재현하지 못해 실시간 판정은 그대로다. 다음 주행은 냉각 문제를 해결한 뒤 조회 잠금 대기와 스레드 CPU 시간을 함께 기록한다.

## 실시간 갱신과 영상 변환 후속 시험

[후속 다섯 회차의 측정값과 원본 해시](m14-2-wall-refresh.json)는 위의 여섯 회차와 분리했다. Host는 시험 중 전체 CPU의 최대 성능 요청을 70%로 제한했다. 회차별 온도 최고 표본은 78~80°C였고 열 제한 카운터의 증분은 모두 0이었다. 실행마다 상한이 100%로 돌아온 것과 엔진 파일을 확인했다. 시험 밖에서 열 제한 카운터가 증가한 구간이 있으므로 냉각 문제가 해결됐다고 볼 수 없다.

| 실행 | 조건 | 첫 송신 p95 | 응답 확인 p95 | 결정 최대 | 최고 속도 | 주기 누락 |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| w14oi | 첫 조회부터 계측 | 50.42ms | 111.53ms | 8.115ms | 6.70km/h | 0 |
| w14oj | 같은 장면의 유효 시간이 조금이라도 늘면 재계획 | 50.77ms | 112.79ms | 10.381ms | 15.03km/h | 1 |
| w14ok | 계획 스레드의 스케줄러 통계 조회 제외 | 49.03ms | 108.78ms | 9.671ms | 19.27km/h | 2 |
| w14ol | 촬영 주기 60ms | 56.38ms | 115.14ms | 10.342ms | 4.41km/h | 0 |
| w14om | 70ms 복귀, RGB 도착 시점부터 변환 | 45.35ms | 101.85ms | 10.139ms | 0.01km/h | 0 |

각각 물리 구간 8,000개를 기록했다. 목표 속도 유지 시간은 모두 0초다. 전송 지연은 보호 전환 뒤까지 집계하므로 실제 제어가 이어진 시간과 구분한다. 조건마다 한 번씩 측정해 개별 변경의 효과를 확정할 수 없다.

- w14oi는 계획 158개가 모두 10ms 안에 결정됐다. 마지막 결정에서 기존 권한 만료까지 6.53ms가 남았지만 새 명령 세 개와 실제 응답이 모두 확인된 시각은 만료보다 2.58ms 늦었다.
- w14oj부터 같은 장면으로 새 계획을 만들 때 연장 폭이 10ms 미만인 경우도 고려했다. 장면 200ms와 계획 80ms 상한, 전체 물리 구간에서 유효해야 한다는 조건은 유지했다. w14oj는 이 갱신을 8번 사용했다. 1,380번 자세의 계획은 제출까지 9.376ms, 결정까지 10.381ms가 걸렸다. 준비 중 실행 대기는 3.053ms였다.
- w14ok에서는 375개가 모두 10ms 안에 결정됐지만 마지막 결정은 이전 권한 만료보다 8.15ms 늦었다. w14ol은 744번 자세에서 제출까지 1.030ms가 걸렸지만 결정은 기한을 0.342ms 넘겼다.
- w14om은 1,142쌍 중 1,079쌍에서 깊이 영상 도착 전 RGB 변환을 시작했고 536쌍은 변환도 끝냈다. 한 번에 한 건만 선행 처리하며 두 영상의 프레임·원본 시각·투영이 일치해야 전송한다. 471번 자세의 계획에서 네이티브 응답을 읽은 뒤 입력을 확정하기까지 7.95ms가 걸렸다. 그동안 스레드 CPU 시간은 1.06ms였다. 스케줄러 통계가 없어 나머지를 특정 원인에 귀속할 수 없다.

### 스레드 전환과 원거리 검출

[후속 실행의 지연과 원본 지문](m14-2-wall-depth.json)을 비교했다. 수신 프로세스 안에서만 Python 인터프리터의 스레드 전환 요청 간격을 1ms로 두고 종료 시 복원했다. 이 값이 스레드의 실제 실행 주기를 보장하지는 않는다. 각 회차의 장면과 종료 지점이 달라 최고 속도 차이 전체를 이 설정의 효과로 볼 수 없다.

| 실행 | 변경 | 계획 결정 건수 | 결정 최대 | 회신 p95 | 최고 속도 | 물리 주기 누락 |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| w14on | 수신 프로세스 전환 간격 | 706 | 9.662ms | 103.41ms | 36.68km/h | 0 |
| w14oo | 작은 상자의 전체 깊이 검사 | 711 | 8.606ms | 105.76ms | 37.19km/h | 5 |
| w14op | 검출이 사라진 영역의 깊이 재검사 | 489 | 10.660ms | 101.25ms | 25.06km/h | 0 |

w14on에서 2730번 보행자 후보 상자의 고유한 깊이 표본은 15개였다. 9×9 격자가 작은 상자에서 같은 픽셀에 겹쳤다. 최소 20개 조건을 충족하지 못해 보호를 선택했다. 원본 상자는 기록됐지만 마지막 검출 16쌍에 해당 깊이 영상은 남지 않았다.

w14oo부터 첫 검출 영상도 보관했다. 원래 격자의 표본이 20개 미만이고 모두 80m 밖일 때만 상자 안을 전수 검사한다. 온전히 포함된 픽셀 20개 이상을 요구하며 경계에 일부만 포함된 픽셀도 빠짐없이 확인한다. 상자가 1,024픽셀을 초과하거나 하나라도 무효이거나 가까우면 이 경로로 범위 밖이라고 판정할 수 없다. 속도나 위치를 추정하지 않는다.

- w14oo의 2736번은 고유 표본 15개, 상자 전체 135픽셀이었다. 저장한 깊이 영상의 지문을 송신·수신 기록과 대조해 거리를 별도로 계산했다. 123.12~440.19m로 모두 관측 범위 밖이었다. 2771번에서 검출이 사라지자 추적 상실로 보호를 선택했다. 이전 계획의 유효기간이 18.06ms 남은 시점이었다.
- w14op부터 직전 한 개의 원거리 보행자 후보가 사라진 경우에만 이전 상자를 양쪽으로 확장해 **현재** 깊이를 확인한다. 3m/s의 이동 상한을 지난 관측 시간에 적용해 80m에서의 픽셀 이동을 올림하고 한 픽셀을 더한다. 이전과 현재의 관측 통로가 모두 비어 있어야 하며, 범위 안에서 측정된 대상은 이 처리에서 제외한다. w14op은 그 위치에 도달하지 못했다. 자세 1989번에서 조회 요청 후 읽기까지 3.407ms, 읽기 후 입력 구성까지 4.004ms가 걸렸다. 제출 시각은 시작 후 9.833ms였고 결정 기한을 0.660ms 넘겼다.

### 원거리 차량과 전송 지연 확인

w14oq와 w14or는 자세를 전달할 때 다음 조회를 미리 보냈다. 일부 조회가 기록된 계획 시작 시각보다 앞서므로 이 두 회차의 결정 시간으로 기존 10ms 조건을 판정할 수 없다. 이 비교 코드는 별도 실험 폴더에 보존했다. 아래 차량 확인 프로필은 원래 조회 순서를 사용한다.

- w14oq에서 최고 속도는 20.22km/h였다. 1672번부터 1679번까지 영상 응답이 90.8ms에서 123.5ms로 길어졌다. 1690번에서 기존 명령이 다음 물리 구간 전체를 포함할 수 없어 CARLA가 보호를 선택했다. 다음 계획의 결정은 직전 만료보다 4.95ms 늦었다.
- w14or의 최고 속도는 10.75km/h였다. Linux TCP_INFO로 이 영상 연결의 1,142쌍을 관측했다. 송신 데이터 1,813,425,353바이트에서 재전송, 수신 창과 송신 버퍼 용량 때문에 대기한 시간은 모두 0이었다. 커널이 추정한 왕복 시간 p95는 6.57ms였다. 이전 실행의 통신 상태는 이 수치로 확인할 수 없다.
- w14or에서 1108번 승용차 후보의 상자 안 77픽셀 중 가장 가까운 거리는 230.69m였다. 1115번에서 후보가 사라졌고, 이전 권한이 32.62ms 남았을 때 보호를 선택했다. 이때 촬영한 깊이 영상에서 이전 상자의 각 변을 10픽셀씩 넓힌 837픽셀은 모두 115.17m 이상이었다. 차량 이동 상한 8m/s와 70ms 간격으로 계산한 범위다.

동일한 두 장의 원본 깊이, RGB 검출 결과와 위치 입력을 Orin NX에서 재생했다. 원래 빌드는 1108번에서 깊이 부족, 1115번에서 추적 상실로 판정했다. 작은 상자를 전수 확인한 빌드는 1108번에서 관측 범위 밖으로 판정했지만 1115번에서 여전히 추적을 잃었다. 차량 이동 여유를 포함한 빌드에서는 1115번의 현재 깊이로 범위 밖임을 확인했다. 이 절차는 두 장의 거리 판정만 비교하며 검출 모델과 제어기를 다시 실행하지 않는다.

w14os는 조회 순서를 원래대로 돌리고 차량 확인을 추가한 실행이다. 456번에서 정상 명령이 만료됐고, 정상 적용 1구간의 속도는 0km/h였다. 원거리 차량을 확인할 위치까지 도달하지 못했다. 375~445번 영상의 첫 전송 지연은 48.2ms에서 99.6ms로, 응답 확인은 127.7ms에서 167.9ms로 늘었다. 전체 1,142쌍에서 재전송은 0바이트였지만 수신 창 때문에 송신이 제한된 시간은 누적 1.159초였다. 이 누적값을 특정 프레임 하나의 지연 원인으로 볼 수 없다.

여섯 회차에서 Host 최고 온도는 78~83°C였고 열 제한 카운터 증가량은 0이었다. 각 실행 후 CPU 상한 100% 복원과 엔진 지문, 외장 사본을 대조했다. 두 장치에서 차량 확인을 포함한 세계 모델 시험 36개가 각각 통과했다. 이 결과는 실시간 정속과 정차의 증거에 포함하지 않는다.

### RGB와 깊이 전송 분리

[세 회차의 수치와 원본 지문](m14-2-wall-dual.json)을 비교했다. 두 연결은 같은 상대 주소와 일회용 32바이트 값으로 짝지었다. 다음 RGB 한 장만 앞서 보낼 수 있다. 깊이는 직전 응답을 검증한 뒤 보냈다. 노출 번호와 시각, 원본 해시, 물리 적용과 계획의 기한은 그대로다. RGB 송신 누계에는 다음 영상이 포함될 수 있다.

| 실행 | 변경 | 앞서 보낸 RGB / 1,142 | 촬영 → 확인 p95 | 촬영 → 첫 물리 적용 p95 | 결정 최대 | 정상 최고 속도 | 물리 누락 |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| w14ot | 전송 분리 | 8 | 106.39ms | 149.10ms | 9.903ms | 38.77km/h | 0 |
| w14ov | 복사 중 Host 인터프리터 잠금 해제 | 5 | 104.57ms | 149.10ms | 9.946ms | 32.82km/h | 1 |
| w14ow | CARLA 허용 CPU에 6 추가 | 2 | 99.52ms | 158.96ms | 10.468ms | 25.41km/h | 0 |

확인 지연은 모든 영상 쌍, 물리 적용 지연은 정상 명령과 연결한 표본만 사용했다. 각각 한 회차라서 속도 차이를 변경의 효과로 단정할 수 없다. w14ou는 격리 실행 디렉터리에 복사 모듈이 빠져 영상을 생성하지 못했다. 원본을 보존하고 모듈을 실행 전 소스 목록과 해시 검사에 포함했다.

- w14ot에서 계획 755건 모두 10ms 이내였지만 2,917번에서 물리 구간 도중 명령이 만료됐다. 직전 2,916번 자세를 읽은 뒤 같은 번호의 IMU 콜백이 도착했다. Orin은 이전 IMU를 사용해 입력 나이를 23.37ms로 판정했다. 2,745번의 원거리 작은 후보와 2,752번의 누락 뒤에도 정상 적용이 이어졌다.
- w14ov에서 영상 준비 CPU 시간 p95는 6.72ms에서 6.01ms로, Host 자세 수신 시작부터 송신 완료까지 p95는 2.23ms에서 1.36ms로 줄었다. 그러나 2,491번에서는 후자가 10.07ms였다. 마지막 계획이 직전 명령 만료보다 7.24ms 늦었다.
- w14ow는 2,021번에 Orin이 보호로 전환했다. 늦은 결정 직전 PLAN 응답을 읽고 입력을 구성하는 데 8.436ms가 지났고, 이 중 해당 스레드의 CPU 시간은 0.903ms였다. 나머지 시간을 응답 해석 비용으로 간주할 수 없다.

세 시험에서 Host 최고 온도는 각각 79, 84, 79°C였다. 논리 CPU 16개에서 시험 중 열 제한 횟수는 증가하지 않았다. w14os 종료와 w14ot 시작 사이 패키지 카운터가 32 증가해 장시간 열 안정성은 미확인이다. 시험마다 CPU 상한 100% 복원과 외장 사본, 엔진 파일을 확인했다.

w14ot는 `--dual`, w14ov와 w14ow는 `--copy`로 소스를 생성한다. CARLA의 CPU 목록은 앞 두 회차에서 `0,1,3,5`, 마지막에 `0,1,3,5,6`이었다. 아래는 복사 모듈을 사용하는 Host 준비와 기록 대조 예다. 실행하는 Python과 같은 ABI의 헤더를 사용한다.

```bash
p=deploy/m12_2r
bash "$p/profiles/prepare_s01_horizon.sh" "$new_source" --copy
c="$new_source/tests/integration/carla"
gcc -std=c11 -O3 -Wall -Wextra -Werror -fPIC -shared $(python3-config --includes) \
  "$c/m14_camera_copy.c" -o "$c/m14_camera_copy$(python3-config --extension-suffix)"
export PYTHONPATH="$new_source/deploy/m12_2r:$new_source/deploy/m12_2:$new_source/deploy:$c:$new_source/tests/integration/perception:$new_source/central/world_model:$new_source"
python3 "$p/profiles/check_horizon_dual.py"
python3 "$p/profiles/check_horizon_copy.py"
root=/e/stratadrive-m141lead/night/long/high/horizon
python3 "$p/measure_horizon.py" "$root"/w14o{t,v,w}
python3 "$p/audit_horizon_link.py" "$root/w14ot/trial"
python3 "$p/audit_active_boundary.py" "$root/w14ow" --controller
```

### 자세 이력 복사와 실행 대기

[w14ox 실측값과 지문](m14-2-wall-history.json)에서 정상 최고 속도는 39.29km/h, 물리 주기 누락은 2회였다. 계획 804건의 최대 결정 시간은 8.335ms였다. 정상 명령에 연결한 영상부터 첫 물리 적용까지 p95는 158.88ms였다. 직전 계획이 만료되기 전에 보호 전환을 결정했다.

`--history`는 중복 입력을 건너뛴 뒤 연속된 번호만 받는 기존 조건을 이용한다. 최근 512개 자세 표본을 일반 사전에 보관하고 가장 오래된 번호를 제거한다. 이전 조회 결과에는 이후 입력이 반영되지 않는다. 조회 시작 시점과 명령 유효기간은 동일하다.

| 조건 | 실제 PLAN 응답 수 | 읽기 완료 → 입력 구성 경과 p95 | 같은 구간 스레드 CPU p95 |
| --- | ---: | ---: | ---: |
| w14ov | 248 | 1.629ms | 0.801ms |
| w14ow | 220 | 1.593ms | 0.668ms |
| w14ox | 327 | 0.738ms | 0.378ms |

w14ox는 w14ov와 같은 CPU 배치를 쓰고 Orin에서 `STRATADRIVE_M13_READER_SCHEDSTAT=1`을 켰다. 계획 제출 전 준비 중 CPU 배정 대기는 p95 1.257ms, 최대 3.508ms였다. 이 구간과 겹친 가비지 수집 기록은 없었다. 이 측정으로 이전 회차의 중단 원인을 확정할 수 없다.

3,002번에서 80m 밖으로 분류한 보행자 후보 하나가 3,009번에 사라졌다. 주행 통로에는 장애물이 없었지만 후보를 둘러싼 전체 영역이 측정 범위 밖이라는 확인을 얻지 못했다. 계획기는 관측 범위 부족으로 두 번 거절했고 Orin이 3,019번에 보호로 전환했다. 첫 검출 누락과 최근 영상만 보관해 이 두 영상은 남지 않았다. 후속 시험에서 실제 추적 상실이 처음 나타난 쌍을 보존했다.

재현은 위 복사 모듈 준비 절차에서 `--copy`를 `--history`로 바꾸고 CPU 목록을 `0,1,3,5`로 설정한다. 모듈 해시까지 대조하려면 상대 경로 `src-history`에서 컴파일할 때 GCC에 `-ffile-prefix-map=src-history=src-copy`를 추가한다. `check_horizon_history.py`는 두 장치에서 실행한다.

```bash
python3 "$p/profiles/check_horizon_history.py"
python3 "$p/audit_horizon_preparation.py" "$root/w14ox/nx/live-plan.jsonl"
python3 "$p/measure_horizon.py" "$root/w14ox"
```

### 기록 지연과 추적 상실

[원본별 측정과 재생 결과](m14-2-wall-loss.json)를 비교했다. 두 회차 모두 8,000개 물리 구간에서 주기 누락은 0회였다. 실시간 주행 조건은 충족하지 못했다. w14oy는 실행 환경 경로 오류, w14ra는 디스크용 여유 공간 검사에서 주행 전에 중단해 제외했다.

| 실행 | Host 통신 기록 위치 | 쓰기 최대 | 대기열 최대 / 512 | 기록 완료 | 결정 최대 | 정상 최고 속도 |
| --- | --- | ---: | ---: | --- | ---: | ---: |
| w14oz | 별도 디스크 | 653.183ms | 512 | 실패 | 7.597ms | 12.63km/h |
| w14rb | 임시 메모리 파일시스템 | 0.095ms | 12 | 완료 | 8.669ms | 39.16km/h |

w14oz에서 쓰기 호출이 끝나기 전에 기록 요청이 거절됐다. Host의 `native.stderr`에 기록 대기열 포화와 연결 상실이 남았다. 1,232번 자세는 Orin에 도착했지만 대응하는 물리 기록을 확인하지 못했다. 보행자나 차량 검출은 한 건도 없었다. 이전 네 회차의 같은 디스크에서 쓰기 최대는 0.465~2.575ms였다. 이번 한 건으로 디스크의 일반적인 지연이나 내부 대기 원인을 추정할 수 없다.

w14rb는 원본 통신 기록만 tmpfs에 625MiB 사전 예약했다. WAL과 로그는 기존 경로에 두고 대기열 길이, 입력 기한과 종료 검사를 유지했다. 디스크용 20GB 여유 검사 대신 tmpfs 여유 4GiB와 Host 가용 메모리 12GiB를 먼저 확인했다. 실행 중 전원이 끊기면 이 기록은 복구할 수 없다. 종료 후 외장 저장소에 쓴 184,349,819바이트를 SHA-256으로 대조했다. 두 회차의 Host 최고 온도는 79°C와 80°C였다. 열 제한 횟수 증가는 없었고 CPU 상한 100% 복원을 확인했다.

**추적 상실은 첫 검출 누락과 달랐다.** `--loss`는 세계 모델이 처음으로 직전 프레임의 대상을 상실했다고 보고할 때 원본 두 쌍을 추가로 보존한다. 이전 기록과 같은 영상은 다시 쓰지 않는다. w14rb의 2,959번 보행자 후보는 거리 측정 범위 밖이었다. 70ms 뒤 검출이 사라졌다. 이전 상자 안에서 가장 가까운 수평 거리는 98.58m였으나, 이동 가능 범위로 5픽셀씩 확장한 560픽셀 중 맨 아래 20픽셀이 80m 이내였다. 최솟값은 79.55m였다. Orin에서 같은 입력으로 거리 범위 밖과 상실 판정을 순서대로 재현했다. 2,976번에 보호로 전환했다. 원거리 확인 기준을 바꾸지 않았다.

재현 시 `--history` 대신 `--loss`를 쓰고 모듈 경로 매핑의 원본을 `src-loss`로 지정한다. 기록 경로는 `STRATADRIVE_M12_WIRE_ROOT`로 지정한다. w14rb에서는 WAL과 다른 장치에 만든 전용 tmpfs 하위 디렉터리를 사용했다. 원본 대조 명령의 `metric`은 동일한 2K 세계 모델 실행 파일이다.

```bash
python3 "$p/profiles/check_horizon_loss.py"
python3 "$p/audit_horizon_box.py" "$root/w14rb/trial"
python3 "$p/profiles/replay_horizon_gap.py" "$root/w14rb/trial" "$metric" --previous 2959
python3 "$p/measure_horizon.py" "$root"/w14{oz,rb}
```

### 추적 상실 때 계획의 유효 시간

[원본과 판정 결과](m14-2-wall-margin.json) · [설계 결정](../docs/archive/design-decisions.md#adr-0199)

**정지 거리가 충분해도 기존 명령을 갱신할 수 없는 경우가 있었다.** w14rb의 2,959번과 2,966번 노출을 두 장치에서 다시 계산했다. 후보는 한 번도 유효 거리에서 위치가 확인되지 않은 보행자 한 명이다. 원래 상자 안쪽은 모두 관측 한계 밖이었고, 이동 가능 영역의 가장자리에서만 가까운 표면을 관측했다. 가장 가까운 표면은 카메라 기준 약 79.55m, 차량 좌표계의 전방 82.48m에 있었다. 추적은 상실 상태로 두고 그 위치에서 관측 통로를 끝냈다.

원래 두 계획 모두 관측 범위 부족으로 거부됐다. 아래는 같은 수신 시각, 위치 센서, 가용 힘과 노선을 사용한 격리 프로필 `--fringe`의 결과다. 남은 거리는 자차 앞부분, 관측 이후 이동과 보행자의 접근 가능 거리를 반영한 값이다. 정지 소요 거리 외에 최소 1m가 필요하다.

| 자세 번호 | 남은 거리 | 정지 소요 거리 | 추적 잔여 시간 | Host와 Orin의 독립 검사 |
| --- | ---: | ---: | ---: | --- |
| 2,975 | 53.13m | 43.61m | 34.486ms | 승인 |
| 2,978 | 53.18m | 43.75m | 4.360ms | 기한 부족으로 거부 |

처음에는 장면과 계획의 만료만 적용해 두 후보가 모두 승인됐다. 추적 정보까지 사용하므로 계획기와 독립 검사기 양쪽에서 원래 추적 만료를 추가로 적용했다. 첫 계획 만료도 기존 명령과 같아 **연속 제어 시간은 늘지 않는다.** 원래 추적보다 1ns 긴 계획을 거부하는 검사까지 두 장치에서 각각 69개를 통과했다. 재생에는 실제 명령 전달과 물리 적용이 포함되지 않는다.

**실시간 주행 w14rc**는 추적 만료 상한 추가 전의 시험이다. 해당 후보가 등장하기 전에 13.68km/h에서 보호로 전환했다. 계획 279건의 결정 시간은 최대 6.515ms, 물리 주기 누락은 1회였다. 직전 장면 만료를 기준으로 Orin에서 1,283번 거리 계산이 9.103ms 전에 끝났고, 1,295번 자세와 결합한 계획은 4.119ms 뒤에 시작해 6.695ms 뒤에 결정됐다. 1,294번 이후에 기존 권한으로 물리 구간을 마칠 수 없었다. 거리 계산 종료에서 계획 시작까지 13.222ms가 지났다.

**계획기 실행 대기를 없애도 입력 기한이 겹치지 않았다.** Orin 시계에서 1,294번 IMU는 거리 계산이 끝났을 때 10.651ms가 지났다. IMU 수명 20ms에서 결정에 허용한 10ms를 남기려면 0.651ms 앞서 시작해야 했다. 1,295번 IMU의 원본 시각은 이미 기존 권한 만료보다 1.300ms 늦었다. 두 IMU의 원본 시각 차이는 21.054ms였다. 이 수치는 Host와 Orin의 시계를 직접 뺀 값이 아니다. Host 자체 시계에서도 두 물리 상태의 취득 간격은 21.080ms였다. 단일 누락의 근본 원인은 미확인이다. 지연 원인을 더 좁히려면 다음 시험에서 물리 주기 누락과 거리 계산 지연을 함께 확인해야 한다.

```bash
p=deploy/m12_2r
PYTHONPATH=.:deploy:tests/integration/carla python3 "$p/audit_horizon_preparation.py" \
    "$root/w14rc/nx/live-plan.jsonl" --pose-pipeline "$root/w14rc/nx/pose-pipeline.csv"
```

기록 대기열은 최대 10건, 쓰기 최대 0.123ms였다. Host는 최고 79°C였고 시험 중 16개 논리 CPU의 열 제한 횟수는 증가하지 않았다. 다만 w14rb 종료와 이번 시험 시작 사이 패키지 카운터가 3 늘어 장시간 열 안정성은 확인하지 못했다. 원본 사본을 대조하고 CPU 상한 100% 복원과 엔진 파일을 확인했다.

저장된 w14rb 로그가 있는 `root`와 비어 있는 작업 경로 `work`를 지정하면 아래 순서로 재생할 수 있다. 별도 재생 패치는 같은 2K 카메라 규격의 오프라인 진입점만 추가한다.

```bash
p="$PWD/deploy/m12_2r/profiles"
src="$work/src"
bash "$p/prepare_s01_horizon.sh" "$src" --fringe
(cd "$src" && git apply --no-index "$p/horizon-gap-replay.patch")
cmake -G Ninja -S "$src" -B "$work/build" -DCMAKE_BUILD_TYPE=Release -DBUILD_TESTING=ON \
    -DSTRATADRIVE_M7_FUNCTIONAL_TESTS=ON -DSTRATADRIVE_M7_CONTRACT_TESTS=ON
cmake --build "$work/build" --parallel 2 --target m11_metric_replay m11_classical_replay m7_functional_test metric_world_model_test
ctest --test-dir "$work/build" -R 'MetricWorld|ClassicalPlanner|PlanSupervisor' --output-on-failure
b="$work/build/tests/integration/carla/m7_1f"
PYTHONPATH="$src:$src/deploy:$src/deploy/m12_2r:$src/tests/integration/carla:$PWD/tests/integration/perception" \
    python3 "$p/replay_gap_planner.py" "$root/w14rb" "$b/m11_metric_replay" \
    "$b/m11_classical_replay" "$root/w14rb-route.txt" --previous 2959
```

### 후속 시험 재현

기존 빌드에서 `--reuse`를 w14oi에, `--refresh`를 w14oj~w14ol에, `--early`를 w14om에 사용했다. w14oi에는 별도로 실행 서버의 CPU 배치를 지정했다. `--refresh`와 `--early`는 `STRATADRIVE_M14_SERVER_CPUS=0,1,3,5`를 사용한다. w14oi·w14oj에서만 Orin의 `STRATADRIVE_M13_READER_SCHEDSTAT=1`을 켜고, 다섯 회차 모두 계획과 원본 시간 계측을 유지했다. 촬영 주기는 w14ol만 물리 6구간, 나머지는 7구간이다.

```bash
root=/e/stratadrive-m141lead/night/long/high/horizon
p=deploy/m12_2r
bash "$p/profiles/prepare_s01_horizon.sh" "$new_source" --early
export PYTHONPATH="$new_source/deploy/m12_2r:$new_source/deploy/m12_2:$new_source/deploy:$new_source/tests/integration/carla:$new_source/tests/integration/perception:$new_source/central/world_model:$new_source"
python3 "$p/profiles/check_horizon_early.py"
python3 "$p/profiles/check_horizon_refresh.py"
python3 "$p/measure_horizon.py" "$root"/w14o{i,j,k,l,m}
python3 "$p/audit_horizon_preparation.py" "$root/w14om/nx/live-plan.jsonl"
python3 "$p/audit_active_boundary.py" "$root/w14oi" --controller
```

w14on·w14oo·w14op·w14os의 소스 옵션은 순서대로 `--switch`, `--dense`, `--far`, `--range`다. 앞선 변경을 순서대로 포함한다. w14oq와 w14or의 선행 조회 트리는 외부 시험 디렉터리 `src-query`와 `src-link`에 남겼다. 아래 명령은 새 디렉터리와 Linux 환경을 사용한다. 원본이 있어야 영상 지문과 통신 통계를 대조할 수 있다. `$metric`은 해당 트리에서 빌드한 `m11_metric_replay` 경로다.

```bash
bash "$p/profiles/prepare_s01_horizon.sh" "$range_source" --range
export PYTHONPATH="$range_source/deploy/m12_2r:$range_source/deploy/m12_2:$range_source/deploy:$range_source/tests/integration/carla:$range_source/tests/integration/perception:$range_source/central/world_model:$range_source"
for profile in early refresh dense far range
do
    python3 "$p/profiles/check_horizon_$profile.py" || break
done
python3 "$p/audit_horizon_box.py" "$root/w14or/trial"
python3 "$p/audit_horizon_link.py" "$root/w14os/trial"
python3 "$p/profiles/replay_horizon_gap.py" "$root/w14or/trial" "$metric"
```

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

다음 계측 주행의 로그를 저장한 뒤 저장소 루트에서 `PYTHONPATH=.:deploy:tests/integration/carla python3 deploy/m12_2r/audit_horizon_preparation.py "$run/nx/live-plan.jsonl"`을 실행한다. 분석기와 기존 Learned 계측의 단위 검사는 `python3 -m unittest discover -s deploy/m12_2r -p "test_horizon_preparation.py"`와 같은 명령으로 `test_learned_worker.py`까지 확인한다.

### 경합 비교 재현

Orin에서 위 조회 재사용 트리와 4분할 코덱을 사용한다. `objects` 아래에 [장애물 재생 절차](m14-obstacle-replay.md#재현)의 `improved/double-car40-c`, `improved/double-rapid-h`와 `--closing` 빌드의 `m11_classical_replay`를 둔다. `runtime`은 D-FINE Nano 640 모델과 960→640 CUDA 전처리 라이브러리가 있는 디렉터리이고 `manifest`는 모델 4302의 `native.manifest`다. `folder`에는 원본 `w14oh/trial`의 두 보존 디렉터리에서 프레임별 `*-rgb.bgra`, `*-depth.bgra`를 모은다. 실행 환경은 CUDA 그래프를 지원하는 Orin용 Python이다.

```bash
export PYTHONPATH="$work/lookup:$work/lookup/deploy:$work/lookup/deploy/m12_2r:$work/lookup/tests/integration/carla:$PWD:$PWD/deploy:$PWD/tests/integration/carla:$PWD/tests/integration/perception"
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
python3 -c 'import json; print(json.dumps(json.load(open("deploy/m14-2-contention.json"))["images"]))' > "$folder/images.json"
for mode in paired individual process
do
    python3 deploy/m12_2r/benchmark_horizon_contention.py "$mode" --folder "$folder" \
        --runtime "$runtime" --codec "$work/zstd-q.so" --objects "$objects" \
        --manifest "$manifest" > "$folder/$mode.jsonl" || break
done
```

원본 로그가 있는 Host에서 아래와 같이 판정한다. 새로 측정한 경우 `$root/overlap`을 새 결과와 영상이 있는 경로로 바꾸고 출력만 확인한다. `--live`를 생략하면 저장한 주행 로그 없이 재생 결과만 점검한다.

```bash
PYTHONPATH=deploy python3 deploy/m12_2r/compare_horizon_contention.py "$root/overlap" --live "$root" | cmp - deploy/m14-2-contention.json
```

## 원래 추적 만료와 Host 물리 누락의 분리 검증

2026-12-17에 두 원본을 별도로 재생했다. 40km/h 기능 결과는 유지한다. 실시간 SIL은 미수용이며 새 주행은 없었다.

- w14rb에서 기존 조기 발행 검사와 사후 감사는 장면 만료와 80ms 중 이른 값만 기대했다. 보행자 추적을 잃은 뒤의 제한적 통과 후보는 그보다 이른 **마지막 실제 관측의 만료**도 지켜야 한다. 격리한 `--authority`는 송신부가 추적 원본을 사용하고 감사기는 직전 검출과 NX 물리 수신 기록에서 독립적으로 만료를 계산한다. 동일 관측 ID, 분류, 상실 사유, 단일 객체, 나이와 10ms 전체 구간을 확인한다. Learned에는 적용하지 않는다.
- 노출 2959→2966에서 자세 2975는 34.486ms가 남았다. 네이티브 계획·발행 검사·수신 원본 감사가 모두 NX 시각 1122124349115450ns에서 끝났다. 자세 2978은 4.360ms만 남아 셋 모두 거부했다. 이는 두 입력의 재생 결과다. 새로운 관측 없이 다음 슬롯의 정상 권한을 확보할 수 없다.
- w14ox의 물리 기록은 프레임이 연속됐지만 1082와 2293 다음 예약 간격이 각각 20ms였다. 아래 수치는 직전 Host 예약 기준 실제 경과 ms다. 두 구간 모두 적용 중 만료는 없었고, 후속 3019 부근의 인식 상실과 시점이 다르다.

| 프레임 | 첫 처리 | 선택 | 적용 | 물리 종료 | 획득 종료 | 인코딩 시작~끝 | 발행 |
|---|---:|---:|---:|---:|---:|---:|---:|
| 1082 | 0.003 | 9.852 | 9.990 | 11.157 | 11.327 | 11.456~11.884 | 11.888 |
| 2293 | 0.002 | 8.359 | 8.484 | 9.488 | 9.641 | 9.754~10.160 | 10.164 |

두 경우 모두 첫 처리와 최종 선택 사이가 길었다. 첫 회차는 물리 처리 중, 둘째는 인코딩 중에 다음 예약에 도달했다. 반면 20km/h w14ls의 2837은 적용 0.119ms, 물리 종료 29.634ms, 발행 30.185ms로 3회 누락과 적용 중 만료가 함께 발생했다. 누락 위치만으로 추론 경합이 원인이라고 단정할 수 없다.

위 재생 명령의 새 작업 폴더에서 `--fringe` 대신 `--authority`를 지정하고 아래를 실행한다. 이번 검증은 보존한 fringe 소스에 두 Python 모듈 패치만 적용하고 같은 C++ 실행 파일을 사용했다. 결과는 외장 `night/long/high/horizon/authority/{confirm,gaps,s01}.json`에 있다.

```bash
export PYTHONPATH="$src:$src/deploy:$src/deploy/m12_2r:$src/tests/integration/carla:$src/tests/integration/perception"
python3 "$p/check_horizon_authority.py"
python3 "$p/replay_gap_planner.py" "$root/w14rb" "$b/m11_metric_replay" \
    "$b/m11_classical_replay" "$root/w14rb-route.txt" --previous 2959 --check-expiry
python3 deploy/m12_2r/wall_release_gaps.py "$root/w14ox"
```
