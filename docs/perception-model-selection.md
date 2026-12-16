# 영상 인지 모델 선정과 Jetson 배포

## 현재 판단

모델의 **독립 검출 품질**, **주어진 장비에서의 처리 시간**, **차량 제어에 사용한 결과**를 구분한다. 모델과 입력 해상도는 시험마다 다르다.

| 용도 | 확인한 범위 |
| --- | --- |
| Host 인지 기능 | [M10 실행 안내](perception-guide.md)는 기본 YOLOX-S/640과 선택형 D-FINE/960을 구분한다. |
| 분산 기능 기준 | [D-FINE-M960의 Orin NX CUDA 실행](../deploy/m12-1-orin-nx.md#d-fine-m960-cuda)과 [M12 기준 자산](../deploy/README.md#reference-자산)을 사용했다. |
| 실시간 운행 | [Orin NX 후보 비교](../deploy/m12-1c-orin-nx.md)에서는 독립 검출 품질을 충족한 실시간 후보가 없었다. [M13 저속 시험](../deploy/m13-24-active-endurance.md)은 960×576 영상에서 제어 연속성을 확인했다. 실시간 정지 차량·보행자 대응은 남아 있다. |

### Host 품질과 지연 비교

D-FINE-M/960의 6개 영역을 한 배치로 처리하고 YOLOX-S와 후속 검사를 조합한 후보는 2K 평가 영상 891장의 장소별 품질 기준을 통과했다. 정밀도 94.14%, 재현율 96.06%였다. CARLA 동시 실행에서 취득 후 100ms 이내에 끝난 검출은 144/278장이었고 첫 제어기 조회까지 p95는 119.5ms였다. 이 수치는 해당 Host 조합에만 적용한다.

[단일 입력·배치 비교](test-plan/evidence/m10_quality_pipeline_v4/README.md) · [최초 보류 평가](test-plan/evidence/m10_bus_support_v1/README.md) · [기존 배포 원칙](archive/design-decisions.md#adr-0003)

## 기준 모델과 개발 비교 V1

YOLOX-S는 초기 RGB→추론→C++ 경계 검증을 위한 기준 모델이다. 여러 계열을 비교하여 최적으로
확정한 모델이 아니다. 추가 학습 L6도 최종 품질 기준을 통과하지 못했다. 이후 공개 사전학습 모델을 비교했다.

[개발 비교 V1](test-plan/evidence/m10_model_screen_v1/README.md)은 이미 소비한4개 도로의
개발 영상324장·516개 visible GT를 같은5개 모델에 입력했다. 새 보류를 사용하지 않았다.
모든 모델은 FP32/batch1이며 confidence.35다. 모델 고유 입력 크기·전처리·후처리는 유지했다.

| 사전학습 모델 | 정밀도 | 재현율 | F1 | Host P95 ms | ONNX MB |
| --- | ---: | ---: | ---: | ---: | ---: |
| YOLOX-S | 91.38% | 75.97% | 82.96% | 10.30 | 35.86 |
| YOLOX-M | 93.67% | 83.14% | 88.09% | 11.95 | 101.26 |
| YOLOX-L | 94.23% | 88.57% | 91.31% | 17.34 | 216.75 |
| RT-DETRv2-R18 | 59.41% | 93.02% | 72.51% | 12.10 | 80.46 |
| NanoDet-Plus416 | 51.98% | 40.70% | 45.65% | 7.81 | 3.80 |

이번 설정에서는 L의 균형이 가장 좋다. RT-DETR은 놓치는 객체가 적지만 FP328개가 남았고,
NanoDet은 작은 파일·낮은 Host 지연과 낮은 재현율을 함께 기록했다. 공통 confidence를 사용한
초기 비교이므로 모델별 score calibration/최적 설정이나 전체 모델 계열의 우열을 확정하지 않는다.
Jetson 지연·전력·메모리의 순위도 이 Host 표로 판단하지 않는다.

L만 개발 전체 절대 기준을 모두 통과했다. 그래도 S 대비 정밀도 향상은2.85%p로 기존 상대
기준3%p에 미달한다. 이전 [V6의 L 보류 실패](test-plan/evidence/m10_quality_v6/README.md)는
그대로 유효하다. 이번 개발 결과로 그 실패를 상쇄하거나 기본 모델을 교체하지 않는다.
기본 S를 유지하는 것은 교체 검증이 끝나지 않았다는 뜻이며 최적 모델이라는 뜻이 아니다.

후속 [V8 새 Town04 평가](test-plan/evidence/m10_quality_v8/README.md)에서도 L을 검증했다.
새 개발81장은 P93.55%/R89.92%로 절대/상대 PASS였으나, 지명 뒤 취득한 새 보류81장은
P79.65%/R69.77%로 FAIL이다. 보류 person R54.76%·bicycle46.67%·motorcycle25%와
near person2/3이 기준 미달이고 motorcycle recall은 S33.33%보다 낮았다. 전체 개선만으로
이 실패를 상쇄하지 않는다. L이 최종 적합 모델이라는 결론을 내리지 않았다.

새 Town04의 개발 자료는 후속 후보 설계에 사용할 수 있지만 소비한 보류는 설계/재선정이나
새 수용 평가에 재사용하지 않는다. 추가 학습과 보드 최적화를 필수 다음 작업으로 두지 않는다.

## 사전학습 후보 확대와 confidence 비교 V2

[V2 개발 비교](test-plan/evidence/m10_model_screen_v2/README.md)는 S/L·RT-DETRv2-R18에
공식 D-FINE-M, RT-DETRv4-S, ModelScope DAMO TinyNAS-L25-S legacy를 추가했다.
각 모델의 가중치·FP32/native 전후처리를 고정했다. 기존 개발324장으로 사전8점 confidence
grid를 비교하고 **모든 모델의 설정을 봉인한 뒤** Town04 개발81장을 확인했다.
새 보류 수용이나 신규 RGB 수집이 아니다.

| 모델 | 선택 confidence | 앞선4개 도로 P / R | Town04 개발 P / R | 절대 기준: 앞선 도로 / Town04 |
| --- | ---: | ---: | ---: | --- |
| YOLOX-S | 0.40 | 93.03 / 75.00% | 91.00 / 70.54% | FAIL / FAIL |
| YOLOX-L | 0.35 | 94.23 / 88.57% | 93.55 / 89.92% | PASS / PASS |
| RT-DETRv2-R18 | 0.50 | 84.06 / 85.85% | 88.10 / 86.05% | FAIL / FAIL |
| D-FINE-M | 0.50 | 78.28 / 90.12% | 88.15 / 92.25% | FAIL / PASS |
| RT-DETRv4-S | 0.50 | 94.10 / 83.53% | 92.62 / 87.60% | FAIL / FAIL |
| DAMO legacy-S | 0.35 | 67.63 / 81.40% | 74.10 / 79.84% | FAIL / FAIL |

D-FINE의 Town04 재현율과 RT-DETRv4의 precision/Host 지연은 후속 검토 가치가 있다.
그러나 D-FINE은 앞선 도로에서 FP129개가 남고, RT-DETRv4는 앞선 도로의 person66.07%·
bicycle61.67%, Town04 bicycle60%가 기준70%에 못 미친다. L의 과거 V6/V8 보류 FAIL은
이 개발 결과와 별도로 유지한다. 아직 전체 조건을 충족한 최종 Reference를 지명하지 않았다.

공통0.35 결과도 모두 보존했다. 예를 들어 RT-DETRv4의 앞선 도로 P72.98%/R91.09%는
선택0.50에서 P94.10%/R83.53%가 된다. 모델 간 score 척도가 다르므로 공통 threshold
한 점이나 한 도로 결과로 우열을 확정하지 않는다. 이 개발 비교에서 기준을 조정하지 않았다.
0.35 미만 탐색값은 별도 offline 자료형이고 기본 runtime의0.35 계약은 유지한다.

후속 [오류 분석](test-plan/evidence/m10_model_diagnostics_v1/README.md)은 D-FINE calibration
누락51건 중49건, RT-DETRv4 누락85건 중84건에서 맞는 클래스·IoU0.5 박스가 신뢰도0.50
미만으로 제외됐음을 확인했다. D-FINE FP129건 중98건은 positive GT와 IoU0.1도 겹치지
않았고95건은 V4의 반복 배경에 집중됐다. 선택한 세 사례는 원본 instance 영상과 GT를
재구성해 Buildings/Walls·Static/Poles·Bus 영역임을 확인했다. 다른 클래스 겹침을 의미 원인으로
단정하거나 GT/FP를 바꾸지 않았다.

별도 [클래스별 confidence 실험](test-plan/evidence/m10_class_calibration_v1/README.md)은
원래 가중치·입력·native top300을 유지한 채 모델당15,625개 조합을 개발324장에서 비교했다.
class0/1/2/3/5/7 순서로 D-FINE은 `[.60,.40,.70,.50,.50,.60]`, RT-DETRv4는
`[.40,.40,.60,.50,.60,.60]`을 고정했다.0.35 하한과 기존 절대/상대 기준을 유지했다.

| 고정 클래스별 설정 | Calibration P / R | 이미 소비한 Town04 개발 P / R | 절대 기준 cal / Town04 | 상대 기준 cal / Town04 |
| --- | ---: | ---: | --- | --- |
| D-FINE-M | 92.00 / 89.15% | 89.84 / 89.15% | PASS / PASS | FAIL / FAIL |
| RT-DETRv4-S | 85.74 / 88.57% | 86.36 / 88.37% | PASS / FAIL | FAIL / FAIL |

D-FINE의 calibration FP는129→40으로 줄었다. 그래도 calibration에서 bus recall95%가
S100%보다 낮고, Town04 precision 향상은2.93%p로3%p에 미달한다. RT-DETRv4의 Town04
bicycle recall60%도 남았다. Town04는 이미 소비한 개발 regression이며 새 보류나 독립 수용이
아니다. 이 결과를 보고 설정을 다시 조정하지 않았다.

새 보류 평가에 넣을 **개발 후보는 D-FINE-M 클래스별 설정으로 고정**한다.
[파생 후보 프로파일](../profiles/perception-class-calibration-candidates-v1.json)은 기존 model/
전처리/source/selection SHA와 설정을 묶으며 runtime profile이 아니다. 이어서 새 quality
protocol에서 S와 이 단일 후보·기존 gate를 고정해 새 준비/개발/보류를 취득했고, 아래 V9 결과를 따른다.
최종 Reference 채택은 미완료이며 과거 calibration 상대 기준 FAIL과 기본 S를 유지한다.

## 배포 시 확인할 항목

- 모델·가중치·출처 revision·license·SHA256을 고정하고 재현 가능한 추론 입력/출력을 둔다.
- ONNX graph의 opset·custom domain·입출력·별도 가중치·배포 도구 경로를 확인한다.
- 모델과 전후처리를 live 수신 계약에서 분리하여, 나중에 보드별 runtime을 연결할 수 있게 한다.
- Thor/Orin NX에서 각각 빌드·배포·검증할 기록을 남긴다. 두 보드의 동일 binary/engine을 가정하지 않는다.

V1의5개 graph는 custom domain이 없고 ORT CPU/CUDA 검사를 통과했다. RT-DETR에는
opset16 GridSample9개, NanoDet에는 graph input으로 노출된 initializer158개가 있다.
이 정보는 후속 변환 때 확인할 항목이다. TensorRT import나 Jetson 지원을 확인한 결과는 아니다.

V2의6개 graph도 custom domain/외부 initializer가 없고 ORT CPU/CUDA를 통과했다.
D-FINE에는 GridSample12개, RT-DETRv4에는9개가 있다. 모델별 opset·operator·입출력
목록은 [배포 고려 기록](test-plan/evidence/m10_model_screen_v2/deployment-review.json)에 둔다.
ONNX Runtime 실행 결과는 TensorRT 변환 후의 정확도와 전체 처리 시간을 보장하지 않는다.

## 후속 순서

1. 모델·입력 크기·전처리·신뢰도 기준을 바꾸면 개발 자료에서 후보를 고정한다. V1–V9에서 이미 판정에 사용한 보류 영상과 예측은 새 평가에 재사용하지 않는다.
2. 독립된 경로에서 품질을 측정하고, 실제 카메라 입력부터 제어기 조회까지 지연과 누락을 함께 확인한다.
3. AGX Thor 또는 다른 실행 환경과 비교할 때는 [기준 입력과 계측 조건](../benchmark/README.md)을 고정한다. TensorRT·FP16/INT8 등으로 전환할 경우 같은 조건에서 정확도와 차량 응답을 다시 검증한다.

## 고정 후보의 새 도로 평가 V9

[V9 새 평가](test-plan/evidence/m10_quality_v9/README.md)는 전체 미사용 경로38/85를 지도만으로
선정하고 모델 없는 준비198장·새 개발/보류 각81장을 평가했다. 고정 D-FINE-M은 개발
P95.20%/R92.25%로 절대·상대 PASS다. 봉인 이후 취득한 보류는 P86.09%/R76.74%로,
상대 PASS지만 전체 recall과 person/motorcycle 각50%가 절대 기준에 미달한다.
V9 당시에는 해당 후보를 채택하지 않았고 보류 영상으로 설정을 다시 고르지 않았다. 원본 459쌍과 실패·복구 기록, 전체 모델 입력 324개, 소스 재감사를 보존했다. 이후 평가에서 제외한 RGB는 5,449개다.

## 입력 해상도와 car-confidence 후속 후보

[입력 해상도 비교](test-plan/evidence/m10_resolution_v2/README.md)는 기존 가중치로640/960/1280을
시도했다. 원래 수치 실패와640 cache reference 오류·복구를 보존하고,1280은 수치 미달로 제외했다.
새 BASIC backend의640/960은 native CPU/CUDA6건을 통과했다.960은 개발405장에서 P94.66%/
R90.70%로 개선됐지만, 소비한 V9 개발의 car recall32/33→31/33 때문에 원래 후보는 거절했다.

별도 고정한 car confidence.70→.60 후속은486개 개발/설계에서 P95.15%/R91.34%·모든 site
절대 gate와 S-relative·640 무회귀를 통과했다. V9 개발도 변경 설계에 사용했으므로 독립 검증이
아니다. [파생 후보 프로파일](../profiles/perception-resolution-candidates-v1.json)은 새960 ONNX/
전처리/BASIC/vector/backend와 근거 SHA를 고정한다. 새 학습이나 보드 최적화는 하지 않았다.
이 개발 비교만으로 최종 운용 모델을 확정하지 않았다.

후속 원본 해상도·비동기 처리·2K 지연 비교는 [프로젝트 상태](project-status.md#최신-m10-판단)와
[실행 안내](perception-guide.md#최근-2k-실험)에서 연결한다. 모델 선정용 개발 결과와
live 처리 성능·독립 품질 수용은 각각 판정한다. 상세 경과는 [통합 이력](archive/implementation-history.md#m10-정리-전-상세-기록)에 보존한다.
