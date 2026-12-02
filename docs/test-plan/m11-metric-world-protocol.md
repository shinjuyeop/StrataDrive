# M11-2 Metric World Model 기능 시험

M11 기능 검증 계획의 문턱값과 frozen M10 검출기·M11-1 Localization을 적용한다.
평가는 지정한 평탄 Town04_Opt 직선, 10ms 물리, 2K 두 카메라와 노출+4 frame 수용
배리어의 simulation time으로 한다. [기능 계획](m11-functional-protocol.md#단계와-종료-기준) · [시험 프로파일](../../profiles/m11-metric-world-v1.json)

- Plane 실행은 첫 유효 metric 장면과 별개로 원본 depth를 확인한다. 시야 중앙과 양쪽
  바깥 열의 아래쪽 픽셀에 대해 독립 CARLA raycast의 도로 표면을 사용한다. 실제 원본
  센서 transform으로 계산한 optical-axis 거리와 ray 길이 중 residual이 낮은 쪽을
  선택한다. 중앙과 각 바깥 열에 유효 ray를 요구한다. 선택한 방식의 절대 거리 오차 p95는
  0.10m 이하여야 한다. 입력 보정은 고정 장착값을 쓰며 raycast는 평가 전용이다.
- 2개 정지와 2개 이동 episode는 각각 seed 11, 29를 사용한다. 차체 움직임과 물체 위치는
  독립 ActorSnapshot에 기록한다. 측정 대상은 객체 중심 대신 카메라에 보이는 차체의
  앞쪽 표면이다. GT 비교값은 촬영 시점의 카메라와 객체 OBB의 차체 중심 높이
  교차 방향으로 정의한다. 카메라에서 객체 OBB 중심 쪽으로 쏜 ray가 처음 만나는 OBB
  면의 **수평 거리**를 사용한다. 예상 2D box는 투영한 OBB 꼭짓점에서 구한다.
  Depth의 object ROI나 검출 box로 GT거리를 다시 정의하지 않는다.
- 측정 분모는 촬영 EKF가 Valid인 이후, OBB box의 면적이 64px² 이상이고 전체 box가
  시야 내부에 있는 [2,25]m의 등록 표적이다. 여러 등록 표적의 예상 box가 같은 장면에서
  겹치면 뒤 표적의 투영 면적 50% 이상이 가려진 경우만 별도로 집계한다. 해당 분모에서
  검출·metric 누락을 coverage에 포함한다. 동일 class의 GT와 추정은 box IoU≥0.30의
  일대일 최고 IoU로 연결한다. 유효한 GT 속도는 capture 시점 ActorSnapshot에서 구한다.
  상대 속도 GT는 ego 후륜 축의 평면 속도를 감산하고 평가 frame의 ego 축으로 회전해 계산한다.
- 거리와 평면 속도 벡터 오차는 nearest-rank p95를 사용한다. 거리 p95는 각 표본의
  오차를 max(0.35m, 0.05×실거리)로 나눈 값으로도 검사한다. 등록 거리 구간마다
  가시 표적 30 frame 이상, pair와 위치 coverage≥95%, 속도 p95≤0.50m/s 및
  세 장 이상 연속 가시 표본의 속도 coverage≥90%를 요구한다. 두 episode씩의
  결과와 pooled denominator를 함께 보고한다.
- 최신 pose 조회, 재생·시각 오류·range·calibration, 빈 장면과 depth 장면의 미검출
  돌출, 누락·가림·동일 트랙 단절은 원본 재생과 합성 경계 시험에서 확인한다.
  전체 M11-2의 범위는 인과적인 Host scene 생산·조회·replay다. Planner 운행 판단과
  wall-clock 수용은 후속이다.
