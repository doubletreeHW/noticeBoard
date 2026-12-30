# 방범앱

과제1 설계(요구사항 5개, ERD 6개 테이블)를 바탕으로 회원 기능 등을 보완해 구현한 모바일 웹앱입니다. 보완한 기능 명세와 구조는 [DESIGN.md](DESIGN.md)에, 안전점수를 학습한 방법과 한계는 [MODEL.md](MODEL.md)에 있습니다. Python 3만 있으면 실행되고 따로 설치할 패키지는 없습니다. 지도와 길찾기에는 인터넷 연결이 필요합니다.

## 실행

```
python server.py
```

브라우저에서 http://localhost:8000 을 엽니다. 처음 실행하면 `safeapp.db`가 생기고 시연용 계정과 **가상** 시설 데이터가 들어갑니다.

| 계정 | 비밀번호 | 역할 |
|---|---|---|
| `child1` | `safe1234` | 자녀 (`parent1`이 보호자로 수락된 상태) |
| `parent1` | `safe1234` | 보호자 |
| `admin` | `safe1234` | 관리자 (제보 처리 상태 변경) |

회원가입, 아이디·비밀번호 찾기에는 이메일 인증번호가 필요합니다. 메일 서버를 설정하지 않았다면 인증번호는 **서버를 실행한 창**에 표시됩니다.

예전 버전에서 만든 `safeapp.db`가 있으면 처음 실행할 때 새 구조로 바뀌고, 바뀌기 전 파일은 `safeapp-backup-날짜.db`로 남습니다.

공개된 비밀번호이므로 시연 외의 용도로 쓰기 전에 반드시 바꾸세요.

자녀 위치를 시연하려면 일반 창에서 `child1`, 시크릿 창에서 `parent1`로 로그인합니다. `child1`에서 **위치 직접 지정**으로 위치를 찍고 보호 → **위치 보내기 시작**을 누르면 `parent1`의 보호 화면에 나타납니다.

## 요구사항과 구현

| 요구사항 | 화면 | API | 테이블 |
|---|---|---|---|
| 회원 정보 | 로그인, 회원가입, 내 정보 | `/api/signup` `/api/login` `/api/me` 등 | USER_TB, SESSION_TB, VERIFY_TB, AGREEMENT_TB, CONTACT_TB, PLACE_TB |
| 방범 제보 | 제보 | `/api/reports` | REPORT_TB |
| 방범 인프라 시각화 | 지도 | `/api/infra` | INFRA_TB, INFRA_TYPE_TB |
| 지역 안전 점수 | 주변 | `/api/areas` `/api/area` | AREA_TB, AREA_SCORE_VW |
| 자녀 위치 정보 확인 | 보호 | `/api/location` `/api/children` | LOCATION_TB |
| 안심 경로 추천 (앱 소개) | 안심 경로 | `/api/route/vias` `/api/route/score` | INFRA_TB |

- **안전점수**: 누른 곳 반경 500m 안의 시설로 계산합니다. 배점 × ln(1+개수)의 합이며 100점 만점입니다. 배점은 공공데이터로 학습한 CCTV 11.3, 비상벨 14.0, 파출소 21.1입니다. 지도를 멀리서 볼 때의 색과 순위는 1km 칸별 점수를 씁니다.
- **데이터 부족**: CCTV 공개율이 50% 미만인 시군구는 점수 대신 "데이터 부족"을 보여줍니다. 기준과 지역은 [MODEL.md](MODEL.md)에 있습니다. 가상 데이터를 쓰는 동안에는 나타나지 않습니다.
- **안심 경로**: OpenStreetMap 도보 경로 여러 개와 시설 밀집 지점을 거치는 경로를 후보로 만들고, 경로 50m 안의 시설 수를 1km당으로 바꿔 같은 식으로 점수를 비교합니다. 최단 경로의 1.5배를 넘는 길은 제외합니다.

## 실제 공공데이터 넣기

공개된 자료를 한 번에 내려받아 넣습니다. 서버를 끄고 실행하세요.

```
python fetch_data.py
python import_data.py all
```

CCTV 약 3만 6천 곳, 비상벨 약 3만 3천 곳, 파출소 약 1,800곳이 들어갑니다. **CCTV는 공개 파일이 잘려 있어 실제보다 훨씬 적습니다.** 그래서 지금은 대부분의 지역이 "데이터 부족"으로 나옵니다. 자세한 내용은 [MODEL.md](MODEL.md)를 참고하세요. 회원과 제보는 그대로 남습니다.

직접 받은 파일은 하나씩 넣을 수도 있습니다. 첫 파일을 넣을 때 가상 시설은 모두 지워지고, 같은 유형을 다시 넣으면 새 파일로 교체됩니다.

```
python import_data.py cctv   CCTV파일.csv
python import_data.py bell   비상벨파일.csv
python import_data.py police 파출소파일.xml
```

공개율은 CCTV를 넣을 때 계산합니다. 이 기능이 생기기 전에 실제 데이터를 넣었다면 한 번 더 넣어야 합니다. 관제센터 자료를 새로 받았다면 `python coverage.py`로 `regions.json`을 다시 만듭니다.

CCTV는 설치목적에 방범·다목적·어린이가 들어간 것만 넣습니다. 전부 넣으려면 `--all-cctv`를 붙입니다.

## 배점 다시 학습하기

```
python train_score.py
```

결과가 `score_model.json`에 저장되고, 서버를 다시 시작하면 적용됩니다.

## 메일 보내기

환경 변수 `SMTP_HOST`, `SMTP_PORT`(기본 587), `SMTP_USER`, `SMTP_PASSWORD`를 설정하면 인증번호, 비밀번호 변경 알림, 제보 처리 결과를 메일로 보냅니다. 설정하지 않으면 보내지 않고 서버 창에만 표시합니다. 이 상태에서는 인증번호가 서버 창에 그대로 보이므로 개발용으로만 쓰세요.

HTTPS로 배포할 때는 `SAFEAPP_HTTPS=1`도 설정하세요. 로그인 쿠키가 암호화된 연결로만 전송됩니다.

## ERD에서 바꾼 점

| 과제1 ERD | 구현 | 이유 |
|---|---|---|
| INFRA_TB.type_id `BIGINT` | `VARCHAR(5)` | 참조하는 INFRA_TYPE_TB.type_id와 타입이 달라 외래키를 만들 수 없음 |
| REPORT_TB.user_id, LOCATION_TB.regist_id `CHAR(20)` | `VARCHAR(20)` | 참조하는 USER_TB.user_id와 타입 통일 |
| AREA_TB.area_score 컬럼 | 뷰 `AREA_SCORE_VW` | 유도 속성을 저장하면 시설이 바뀔 때 값이 어긋남 |
| INFRA_TB의 식별 관계(파란 선) | 비식별 관계 | infra_id만으로 식별되므로 유형ID·구역ID는 일반 외래키 |
| (없음) | USER_TB.parents_accepted `BOOLEAN` 추가 | 보호자가 요청을 수락해야 위치를 볼 수 있게 함 |
| (없음) | USER_TB에 휴대전화, 이메일 인증, 알림 수신, 마지막 로그인, 비밀번호 변경일 추가 | 회원 기능 확장 |
| (없음) | SESSION_TB, VERIFY_TB, AGREEMENT_TB, CONTACT_TB, PLACE_TB 추가 | 로그인된 기기, 이메일 인증, 동의 이력, 비상 연락처, 자주 가는 곳 |
| (없음) | REGION_TB 추가 | 시군구별 CCTV 공개율을 구해 데이터가 부족한 지역의 점수를 숨김 |
| REPORT_TB.user_id `NOT NULL` | `NULL` 허용, 탈퇴 시 NULL | 탈퇴한 뒤에도 제보는 익명으로 남길 수 있게 함 |
| INFRA_TYPE_TB.type_point `INT`, 1·3·5점 | 소수, 11.3·14.0·21.1점 | 공공데이터로 학습한 배점 사용 (MODEL.md) |

ERD에 권한 컬럼이 없어 관리자는 예약 아이디 `admin`으로 구분합니다.

앱은 SQLite로 동작합니다. 같은 구조의 MySQL용 DDL은 `schema_mysql.sql`에 있으며, 개발 PC에 MySQL이 없어 실행해 보지는 못했습니다.

## 한계

- 안전점수는 방범 시설이 갖춰진 정도이며 범죄 위험을 예측하지 않습니다. 범죄 통계와 비교했을 때 뚜렷한 관계가 없었습니다.
- 웹앱이라 화면을 끄거나 탭을 닫으면 위치 전송이 멈춥니다. 백그라운드 전송은 네이티브 앱이 필요합니다.
- 서버는 이 PC에서만 접속됩니다. 휴대폰에서 GPS를 쓰려면 HTTPS로 배포해야 합니다.
- 길찾기는 공개 OpenStreetMap 서버를 사용하므로 출발지·도착지·경유지 좌표가 그 서버로 전송됩니다.
- 로그인·인증번호 요청 횟수 제한은 서버 메모리에 있어 서버를 재시작하면 초기화됩니다.
- 접속 주소로 횟수를 제한하므로, 프록시 뒤에 배포하면 실제 접속 주소를 읽도록 고쳐야 합니다.
- 휴대전화 번호는 형식만 확인하고 문자 인증은 하지 않습니다. 카카오·네이버 같은 간편 로그인도 없습니다.
- 약관은 초안입니다. 실제 서비스를 공개하기 전에 법률 검토가 필요합니다.

## 테스트

```
python -m unittest
```
