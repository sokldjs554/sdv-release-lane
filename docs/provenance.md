# 출처: 재사용한 것과 새로 만든 것

## RDL TestBridge에서 가져온 방식

RDL TestBridge(반도체 레지스터 명세와 RTL 검증)의 파일을 복사해 온 것은 없습니다. 아래 다섯 가지 방식을 참고해 이 저장소에 맞게 다시 썼습니다.

| RDL TestBridge | ReleaseLane | 달라진 점 |
| --- | --- | --- |
| `patching.py`의 프로세스 그룹 실행과 시간 초과 시 그룹 전체 종료 | `proc.py` | 자원 제한(rlimit)과 환경 변수 허용 목록 추가, 오래 떠 있는 서비스용 컨텍스트 추가 |
| `patching.py`의 Git 방식 diff와 패치 안전 검사 | `workspace.py`의 `apply_patch`, `diff` | 수정 전 소스를 사례마다 독립 Git 저장소로 만들어 diff를 계산 |
| `team/workflow.py`의 `BEGIN IMMEDIATE` 트랜잭션과 지문에 묶인 승인 | `release/ledger.py`, `release/deploy.py` | 해시 사슬 이벤트, 요청 키 유일 제약, 릴리스 상태와 프로세스 기록은 새로 만듦 |
| `team/workflow.py`의 작업자 파일 잠금 | 벤치별 `flock` | 잠금 단위가 작업자에서 시험 차량으로 바뀜 |
| `evidence.py`의 모델 응답 형식 검증 | `repair/llm.py`의 JSON 스키마 응답 | 응답이 근거 목록이 아니라 수정 목록 |
| Dockerfile의 CA 번들 secret 마운트 | `Dockerfile`, `docker/runtime.Dockerfile` | 같은 방식 |

가져오지 않은 것: SystemRDL 해석, 레지스터 테스트 생성, LangGraph 에이전트, MCP 서버, pytest 영수증 플러그인, 팀 권한 정책, 데모 화면 설계.

## 새로 만든 것

- VSS 판 비교와 변경 분류(읽기 실패 / 무음 변경 / 영향 없음), 사라진 신호의 대체 후보 추정
- Python AST와 C++ 소스에서 신호 참조 위치 찾기
- Python·C++ 앱 SDK. C++ 런타임은 `sdv.databroker.v1`, `kuksa.val.v1`, `kuksa.val.v2` 세 API를 지원
- 물리 상태를 계약 버전별 신호로 바꾸는 가상 차량과 응답 비교
- VSS 5개 판 × Databroker 3개 판 조합 실행기
- 수정 범위 검사, 세 가지 판정 방식, 준비된 패치 48개와 감사용 차량 상태
- 배포·상태 점검·자동 복구·중복 요청 처리·재시작 복구, 프로세스와 Docker 두 가지 실행 방식
- 워크벤치 화면과 기록 재생

## 외부 자료

| 자료 | 쓰는 방식 | 라이선스 |
| --- | --- | --- |
| [COVESA Vehicle Signal Specification](https://github.com/COVESA/vehicle_signal_specification) 3.1.1, 4.0, 5.1, 6.0, 6.1 | 릴리스 JSON을 실행 시 내려받아 SHA-256 확인. 저장소에 넣지 않음 | MPL-2.0 |
| [Eclipse KUKSA Databroker](https://github.com/eclipse-kuksa/kuksa-databroker) 0.4.4, 0.6.1, 0.7.2 | 릴리스 바이너리를 실행 시 내려받아 SHA-256 확인. 저장소에 넣지 않음 | Apache-2.0 |
| KUKSA Databroker의 `.proto` 파일 (태그 0.6.1) | `sdk/cpp/proto/`에 그대로 포함. C++ 런타임이 gRPC 코드를 생성하는 데 사용 | Apache-2.0 |
| [kuksa-client](https://pypi.org/project/kuksa-client/) 0.6.0 | Python SDK의 의존성 | Apache-2.0 |
| [Eclipse Velocitas](https://github.com/eclipse-velocitas)의 `AppManifest.json` v3 형식 | 앱이 필요한 신호를 선언하는 형식만 따름. 코드는 쓰지 않음 | Apache-2.0 |

VSS 5.1 공식 JSON은 Databroker 세 판 모두 읽지 못합니다(`int16` 신호 두 개의 경계값이 `0.0`으로 적혀 있음). `toolchain.broker_model()`이 정수형 신호의 정수 값 경계를 정수로 바꾼 사본을 만들어 브로커에 넘기고, 바꾼 경로를 기록합니다. 계약 비교에는 원본을 씁니다.
