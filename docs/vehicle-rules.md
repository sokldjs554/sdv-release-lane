# 가상 차량 규칙과 VSS 원문 대조

`src/releaselane/matrix/vehicle.py`의 규칙을 VSS 원문과 대조한 표입니다.

- **근거**: VSS 3.1.1, 4.0, 5.1, 6.0, 6.1의 배포 JSON, 5.0부터라고 쓴 규칙의 경계를 보기 위한 5.0 JSON, v6.1 태그의 `CHANGELOG.md`와 `docs-gen/content/rule_set/basics.md`
- **판단**: "일치"는 원문에 있는 내용, "가정"은 원문에 없어서 정한 내용, "원문과 다름"은 원문과 어긋나는 내용

## 대조표

| 규칙 | VSS 근거 | 판단 |
| --- | --- | --- |
| 주행거리·구간거리는 6.0부터 m 단위 정수 | 5.1까지 `float` km, 6.0부터 `uint32` m. CHANGELOG 6.0에도 있음 | 일치 |
| 정비까지 남은 거리는 계속 km | `DistanceToService`는 다섯 판 모두 `float` km | 일치 |
| 좌석 이름은 4.0부터 `Pos1` 대신 `DriverSide` | 3.1.1에는 `Pos1`만, 4.0부터는 `DriverSide`만 있음 | 일치 |
| `Pos1`과 `Left`가 운전석 쪽 (좌석, 공조, 미러) | CHANGELOG 4.0: `Pos1`은 맨 왼쪽 자리라는 뜻. 운전석이라는 뜻은 아님 | 가정. 좌핸들 차량에서만 맞음 |
| 착석 상태는 6.0부터 `UNKNOWN`, `OCCUPIED`, `EMPTY` | 6.0과 6.1의 허용값이 이 세 가지. `IsOccupied`는 6.0에서 삭제 | 일치 |
| 실내 온도는 5.0 전까지 정수 | 4.0까지 `int8`, 5.0부터 `float` | 일치 |
| 정수로 바꿀 때 버리지 않고 반올림 | 변환 방법은 원문에 없음 | 가정 |
| 엔진 회전수는 6.0부터 `float` | 5.1까지 `uint16`, 6.0부터 `float`. CHANGELOG 6.0에도 있음 | 일치 |
| 엔진 냉각수는 5.0부터 `EngineCoolant.Temperature` | 5.0에 있고, `ECT`의 폐기 표시가 이 이름을 가리킴 | 일치 |
| ★ OBD 신호와 `ECT`를 5.0부터 내보내지 않음 | 5.0과 5.1에 폐기 예정 표시만 붙어 남아 있고, 6.0에서 삭제 | 원문과 다름 (5.x), 일치 (6.0부터) |
| 모터 냉각수는 6.1부터 `ElectricMotor.Front` 아래 | 6.0까지 `ElectricMotor.EngineCoolant`, 6.1부터 위치별 | 일치 |
| 모터 회전수는 6.0부터 `float`, 그 전은 정수 | 5.1까지 `int32`, 6.0부터 `float` | 일치 |
| 모터 회전수는 6.1부터 Front/Rear로 나뉨 | 6.0까지 `ElectricMotor.Speed`, 6.1에서 폐기 예정 기간 없이 삭제되고 위치별 신호 6개 추가. CHANGELOG에는 없음 | 일치. 6개 중 `Front`, `Rear`만 내보냄 |
| 앞 모터는 속도 × 80, 뒤 모터는 그 절반, 앱은 앞 모터를 표시 | 원문에 없음 | 가정 |
| 충전 완료까지 시간은 초 | `TimeToComplete`는 다섯 판 모두 `uint32` s | 일치 |
| 충전 케이블은 5.0부터 충전구별 신호 | 4.0까지 `Charging.IsChargingCableConnected`, 5.0에서 삭제되고 `ChargingPort.*` 추가 | 일치 |
| 케이블은 오른쪽 뒤 충전구에 꽂힘 | 원문에 없음 | 가정 |
| 연료는 4.0부터 비율과 리터로 나뉨 | 3.1.1 `Level`(%), 4.0부터 `RelativeLevel`(%)과 `AbsoluteLevel`(리터) | 일치 |
| 연료 탱크는 48리터 | 원문에 없음 | 가정 |
| 주행 가능 거리는 m | `Range`는 다섯 판 모두 `uint32` m | 일치 |
| 미러 `Yaw`는 `Pan`과 방향이 반대 | `Pan`은 100이 왼쪽 끝, `Yaw`는 양수가 오른쪽. `Pan`의 폐기 표시에도 "direction changes" | 일치 |
| `Yaw`의 크기는 `Pan`과 같고 부호만 반대 | 둘 다 -100~100%이지만 환산식은 원문에 없음 | 가정 |
| ★ `Pan`을 6.0부터 내보내지 않음 | 6.0과 6.1에 폐기 예정 표시만 붙어 남아 있음 | 원문과 다름 |

## ★ 폐기 예정 신호의 공급 중단

VSS의 규칙 문서(`basics.md`의 Deprecation)는 폐기 예정 신호를 두 번째 마이너 판이나 다음 메이저 판 중 빠른 쪽에서 삭제한다고 정하고, 그동안 서버가 옛 신호와 새 신호를 함께 제공하라고 권합니다.

> It is recommended for servers, which are implementing protocols for the vehicle signal specification, to serve old and new nodes during the deprecation period described above.

가상 차량은 폐기 예정이 된 판부터 바로 공급을 끊으므로 이 권고와 반대입니다. 다만 의무가 아니라 권고라서, 공급을 일찍 끊는 차량이 VSS를 어기는 것은 아닙니다. 지금 규칙은 "권고를 따르지 않는 공급자를 만난 경우"로 읽어야 합니다.

`Pan`을 6.0에서도 내보내도록 임시 복사본만 바꿔 C09를 다시 돌린 결과입니다 (필수 조합 VSS 6.0, Databroker 0.7.2).

| 수정안 | 지금 규칙 | `Pan`도 내보낼 때 |
| --- | --- | --- |
| `unchanged` | 실행 실패 (값 없음), 최종 보류 | 실행 통과, 폐기 예정 신호 정적 검사로 최종 보류 |
| `reference` | 승인 | 승인 |
| `keeps-direction` | 보류 (값 불일치) | 보류 (값 불일치) |

OBD 신호와 `ECT`를 5.1에서도 내보내도록 같은 방법으로 바꿔 C06을 다시 돌린 결과입니다 (필수 조합 VSS 5.1, Databroker 0.7.2).

| 수정안 | 지금 규칙 | OBD·`ECT`도 내보낼 때 |
| --- | --- | --- |
| `unchanged` | 실행 실패 (값 없음), 최종 보류 | 실행 통과, 폐기 예정 신호 정적 검사로 최종 보류 |
| `reference` | 승인 | 승인 |
| `deprecated-ect` | 실행 실패 (값 없음), 최종 보류 | 실행 통과, 폐기 예정 신호 정적 검사로 최종 보류 |
| `motor-coolant` | 보류 (값 불일치) | 보류 (값 불일치) |
| `zero-fallback` | 보류 (없는 값을 지어냄) | 보류 (없는 값을 지어냄) |

두 사례의 수정안 8개 모두 최종 판정은 그대로입니다. 고치지 않았거나 폐기 예정 신호로 옮긴 수정안이 보류되는 이유만 "값 없음"에서 "폐기 예정 신호 사용"으로 바뀝니다.

규칙은 그대로 둡니다. 어느 쪽이든 판정이 같고, 공급이 일찍 끊기는 쪽이 앱에 더 불리한 조건이기 때문입니다. 나중에 `Pan` 규칙을 바꾼다면 `tests/test_vehicle.py`의 `test_deprecated_signal_is_no_longer_published`도 함께 고쳐야 합니다.

## 원문에서 모호한 곳

`Yaw`의 설명문은 "right-hand rule"과 "clockwise"를 함께 써서, 어느 쪽에서 보느냐에 따라 방향이 다르게 읽힙니다. 위 판단은 "양수면 오른쪽을 더 잘 보게 조정된 것"이라는 주석과 `Pan`의 폐기 표시를 따랐습니다.
