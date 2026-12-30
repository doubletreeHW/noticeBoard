"""데이터베이스 계층: 스키마, 구역 계산, 샘플 데이터.

테이블/컬럼 이름은 과제1 ERD(USER_TB, REPORT_TB, LOCATION_TB, AREA_TB,
INFRA_TYPE_TB, INFRA_TB)를 따르고, 그 뒤에 더한 테이블은 DESIGN.md에 적었다. MySQL용 DDL은 schema_mysql.sql 참고.
"""
import hashlib
import hmac
import json
import math
import os
import random
import sqlite3
from datetime import datetime, timedelta
from decimal import ROUND_FLOOR, Decimal
from pathlib import Path

import coverage

DB_PATH = Path(os.environ.get("SAFEAPP_DB", Path(__file__).parent / "safeapp.db"))
ADMIN_ID = "admin"  # ERD에 권한 컬럼이 없어 예약 ID로 관리자를 구분한다
CCTV, BELL, POLICE = "T01", "T02", "T03"
LOCATION_KEEP_HOURS = 24  # 자녀 위치 기록 보관 시간
STATUSES = ("대기", "진행", "완료")
CATEGORIES = ("가로등 고장", "방범 사각지대", "시설물 파손", "기타")
MODEL = json.loads((Path(__file__).parent / "score_model.json").read_text(encoding="utf-8"))  # train_score.py 결과
SCORE_RADIUS_M = MODEL["radius"]  # 안전점수를 셀 때 보는 반경

REPORT_TABLE = """
CREATE TABLE IF NOT EXISTS REPORT_TB (
  report_id       INTEGER      PRIMARY KEY AUTOINCREMENT,
  user_id         VARCHAR(20)  NULL REFERENCES USER_TB(user_id) ON DELETE SET NULL,  -- 탈퇴하면 NULL
  report_category VARCHAR(20)  NOT NULL,
  report_title    VARCHAR(50)  NOT NULL,
  report_content  TEXT         NOT NULL,
  report_location VARCHAR(255) NOT NULL,
  report_date     DATETIME     NOT NULL,
  report_status   VARCHAR(20)  NOT NULL DEFAULT '대기'
                  CHECK (report_status IN ('대기','진행','완료'))
);
"""
SCHEMA = """
CREATE TABLE IF NOT EXISTS USER_TB (
  user_id        VARCHAR(20)  PRIMARY KEY,
  user_pw        VARCHAR(255) NOT NULL,
  user_name      VARCHAR(20)  NOT NULL,
  birth_date     DATE         NOT NULL,
  email          VARCHAR(100) NOT NULL,
  parents_id     VARCHAR(20)  NULL REFERENCES USER_TB(user_id) ON DELETE SET NULL,
  created_at     DATETIME     NOT NULL,
  location_agree BOOLEAN      NOT NULL DEFAULT 0,
  parents_accepted BOOLEAN    NOT NULL DEFAULT 0,  -- 보호자가 등록 요청을 수락했는지
  phone          VARCHAR(13)  NULL,
  email_verified BOOLEAN      NOT NULL DEFAULT 0,  -- 인증한 이메일만 로그인에 쓸 수 있다
  notify_agree   BOOLEAN      NOT NULL DEFAULT 1,  -- 제보 처리 결과 메일 수신
  last_login_at  DATETIME     NULL,
  password_changed_at DATETIME NULL,
  CHECK (parents_id IS NULL OR parents_id <> user_id)
);
CREATE UNIQUE INDEX IF NOT EXISTS UQ_USER_EMAIL ON USER_TB(email) WHERE email_verified = 1;
CREATE TABLE IF NOT EXISTS SESSION_TB (  -- 로그인된 기기
  session_id   INTEGER     PRIMARY KEY AUTOINCREMENT,
  token_hash   CHAR(64)    NOT NULL UNIQUE,
  user_id      VARCHAR(20) NOT NULL REFERENCES USER_TB(user_id) ON DELETE CASCADE,
  device       VARCHAR(50) NOT NULL,
  keep_login   BOOLEAN     NOT NULL,
  created_at   DATETIME    NOT NULL,
  last_used_at DATETIME    NOT NULL,
  expires_at   DATETIME    NOT NULL
);
CREATE INDEX IF NOT EXISTS IX_SESSION_USER ON SESSION_TB(user_id);
CREATE TABLE IF NOT EXISTS VERIFY_TB (  -- 이메일 인증번호
  verify_id   VARCHAR(40)  PRIMARY KEY,
  purpose     VARCHAR(10)  NOT NULL CHECK (purpose IN ('signup','find','reset','email')),
  email       VARCHAR(100) NOT NULL,
  user_id     VARCHAR(20)  NULL REFERENCES USER_TB(user_id) ON DELETE CASCADE,
  code_hash   CHAR(64)     NOT NULL,
  tries       INT          NOT NULL DEFAULT 0,
  created_at  DATETIME     NOT NULL,
  expires_at  DATETIME     NOT NULL,
  verified_at DATETIME     NULL
);
CREATE TABLE IF NOT EXISTS AGREEMENT_TB (  -- 약관 동의·철회 이력
  agreement_id  INTEGER     PRIMARY KEY AUTOINCREMENT,
  user_id       VARCHAR(20) NOT NULL REFERENCES USER_TB(user_id) ON DELETE CASCADE,
  agree_type    VARCHAR(10) NOT NULL CHECK (agree_type IN ('terms','privacy','location')),
  agree_version VARCHAR(10) NOT NULL,
  agreed        BOOLEAN     NOT NULL,
  agreed_by     VARCHAR(20) NOT NULL,  -- 만 14세 미만이면 보호자 ID
  agreed_at     DATETIME    NOT NULL
);
CREATE INDEX IF NOT EXISTS IX_AGREEMENT_USER ON AGREEMENT_TB(user_id);
CREATE TABLE IF NOT EXISTS CONTACT_TB (  -- 비상 연락처
  contact_id    INTEGER     PRIMARY KEY AUTOINCREMENT,
  user_id       VARCHAR(20) NOT NULL REFERENCES USER_TB(user_id) ON DELETE CASCADE,
  contact_name  VARCHAR(20) NOT NULL,
  contact_phone VARCHAR(13) NOT NULL
);
CREATE INDEX IF NOT EXISTS IX_CONTACT_USER ON CONTACT_TB(user_id);
CREATE TABLE IF NOT EXISTS PLACE_TB (  -- 자주 가는 곳
  place_id        INTEGER       PRIMARY KEY AUTOINCREMENT,
  user_id         VARCHAR(20)   NOT NULL REFERENCES USER_TB(user_id) ON DELETE CASCADE,
  place_name      VARCHAR(20)   NOT NULL,
  place_latitude  DECIMAL(10,7) NOT NULL,
  place_longitude DECIMAL(10,7) NOT NULL
);
CREATE INDEX IF NOT EXISTS IX_PLACE_USER ON PLACE_TB(user_id);
CREATE TABLE IF NOT EXISTS LOCATION_TB (
  location_id     INTEGER       PRIMARY KEY AUTOINCREMENT,
  regist_id       VARCHAR(20)   NOT NULL REFERENCES USER_TB(user_id) ON DELETE CASCADE,
  child_latitude  DECIMAL(10,7) NOT NULL,
  child_longitude DECIMAL(10,7) NOT NULL,
  timestamp       TIMESTAMP     NOT NULL
);
CREATE INDEX IF NOT EXISTS IX_LOCATION_CHILD ON LOCATION_TB(regist_id, location_id);
CREATE INDEX IF NOT EXISTS IX_LOCATION_TIME ON LOCATION_TB(timestamp);
CREATE TABLE IF NOT EXISTS AREA_TB (
  area_id        INTEGER      PRIMARY KEY AUTOINCREMENT,
  area_latitude  DECIMAL(5,2) NOT NULL,
  area_longitude DECIMAL(5,2) NOT NULL,
  UNIQUE (area_latitude, area_longitude)
);
CREATE TABLE IF NOT EXISTS REGION_TB (  -- 시군구별 CCTV 공개 현황
  region_name VARCHAR(30) PRIMARY KEY,
  cctv_total  INT         NULL,               -- 통합관제센터의 카메라 대수 (모르면 NULL)
  cctv_open   INT         NOT NULL DEFAULT 0  -- 넣은 공개 파일에 있는 카메라 대수
);
CREATE TABLE IF NOT EXISTS INFRA_TYPE_TB (
  type_id    VARCHAR(5)  PRIMARY KEY,
  type_name  VARCHAR(20) NOT NULL UNIQUE,
  type_point REAL        NOT NULL  -- train_score.py가 학습한 배점
);
CREATE TABLE IF NOT EXISTS INFRA_TB (
  infra_id        INTEGER       PRIMARY KEY AUTOINCREMENT,
  type_id         VARCHAR(5)    NOT NULL REFERENCES INFRA_TYPE_TB(type_id),
  area_id         INTEGER       NOT NULL REFERENCES AREA_TB(area_id),
  infra_latitude  DECIMAL(10,7) NOT NULL,
  infra_longitude DECIMAL(10,7) NOT NULL
);
CREATE INDEX IF NOT EXISTS IX_INFRA_AREA ON INFRA_TB(area_id, type_id);
CREATE INDEX IF NOT EXISTS IX_INFRA_POS ON INFRA_TB(infra_latitude, infra_longitude);
-- 구역 점수는 유도 속성이므로 저장하지 않고 계산한다. 예전 정의가 남지 않게 매번 새로 만든다.
BEGIN IMMEDIATE;
DROP VIEW IF EXISTS AREA_SCORE_VW;
CREATE VIEW AREA_SCORE_VW AS
  SELECT a.area_id, a.area_latitude, a.area_longitude,
         COALESCE(SUM(t.type_point * LN(1 + c.infra_count)), 0) AS area_score
  FROM AREA_TB a
  LEFT JOIN (SELECT area_id, type_id, COUNT(*) AS infra_count
             FROM INFRA_TB GROUP BY area_id, type_id) c ON c.area_id = a.area_id
  LEFT JOIN INFRA_TYPE_TB t ON t.type_id = c.type_id
  GROUP BY a.area_id, a.area_latitude, a.area_longitude;
COMMIT;
"""


def connect(path=None):
    con = sqlite3.connect(path or DB_PATH, timeout=30)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    con.create_function("LN", 1, math.log, deterministic=True)  # 수학 함수가 빠진 SQLite에서도 동작하게 한다
    return con


def now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def later(**delta):
    """지금부터 delta만큼 뒤의 시각. (음수면 그만큼 전)"""
    return (datetime.now() + timedelta(**delta)).strftime("%Y-%m-%d %H:%M:%S")


def location_cutoff():
    """이 시각보다 오래된 위치 기록은 보여주지 않고 삭제한다."""
    return later(hours=-LOCATION_KEEP_HOURS)


def purge_locations(con):
    with con:
        return con.execute("DELETE FROM LOCATION_TB WHERE timestamp < ?", (location_cutoff(),)).rowcount


def purge_expired(con):
    with con:
        con.execute("DELETE FROM SESSION_TB WHERE expires_at < ?", (now(),))
        con.execute("DELETE FROM VERIFY_TB WHERE expires_at < ?", (now(),))


def hash_pw(password, salt=None):
    salt = salt or os.urandom(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 300_000)
    return f"{salt.hex()}${digest.hex()}"


def check_pw(password, stored):
    salt = bytes.fromhex(stored.split("$")[0])
    return hmac.compare_digest(hash_pw(password, salt), stored)


def cell(value):
    """좌표를 소수점 둘째 자리까지 끊는다. (float 연산 오차를 피하려고 Decimal 사용)"""
    return float(Decimal(str(value)).quantize(Decimal("0.01"), ROUND_FLOOR))


def distance_m(lat1, lng1, lat2, lng2):
    """도보 거리 규모에서 충분히 정확한 평면 근사 거리(m)."""
    k = math.cos(math.radians((lat1 + lat2) / 2))
    return math.hypot((lat2 - lat1) * 111_320, (lng2 - lng1) * 111_320 * k)


def type_points(con):
    return {r[0]: r[1] for r in con.execute("SELECT type_id, type_point FROM INFRA_TYPE_TB")}


def score(points, counts):
    """배점 × ln(1+개수)의 합. 같은 시설이 몰려 있을수록 하나가 더하는 점수가 줄어든다."""
    return sum(points[t] * math.log1p(n) for t, n in counts.items())


def add_infra(con, type_id, points):
    """(위도, 경도) 목록을 넣고 각 시설을 해당 구역에 연결한다."""
    areas = {(r[0], r[1]): r[2] for r in con.execute(
        "SELECT area_latitude, area_longitude, area_id FROM AREA_TB")}
    rows = []
    for lat, lng in points:
        key = (cell(lat), cell(lng))
        if key not in areas:
            areas[key] = con.execute(
                "INSERT INTO AREA_TB(area_latitude, area_longitude) VALUES (?,?)", key).lastrowid
        rows.append((type_id, areas[key], lat, lng))
    con.executemany("INSERT INTO INFRA_TB(type_id, area_id, infra_latitude, infra_longitude)"
                    " VALUES (?,?,?,?)", rows)
    return len(rows)


def is_sample(con):
    """현재 시설 데이터가 가상 샘플인지 여부 (SQLite user_version에 표시)."""
    return con.execute("PRAGMA user_version").fetchone()[0] == 1


def init(path=None, seed=True):
    """스키마를 만들고, 비어 있는 DB라면 시연용 계정과 가상 시설을 넣는다."""
    con = connect(path)
    migrate(con, Path(path or DB_PATH))
    con.executescript(REPORT_TABLE + SCHEMA)
    with con:  # 다시 학습한 배점이 기존 DB에도 반영되게 한다
        con.executemany(
            "INSERT INTO INFRA_TYPE_TB VALUES (?,?,?)"
            " ON CONFLICT(type_id) DO UPDATE SET type_point=excluded.type_point",
            [(t, name, MODEL["points"][t]) for t, name in
             ((CCTV, "CCTV"), (BELL, "비상벨"), (POLICE, "파출소"))])
        con.executemany(
            "INSERT INTO REGION_TB(region_name, cctv_total) VALUES (?,?)"
            " ON CONFLICT(region_name) DO UPDATE SET cctv_total=excluded.cctv_total",
            coverage.totals().items())
    empty = not con.execute("SELECT 1 FROM USER_TB LIMIT 1").fetchone()
    if seed and empty:
        with con:
            _seed(con)
    con.close()


def migrate(con, path):
    """회원 기능을 넓히기 전에 만든 DB를 새 구조로 바꾼다. 바꾸기 전에 사본을 남긴다."""
    columns = {r["name"] for r in con.execute("PRAGMA table_info(USER_TB)")}
    if not columns or "email_verified" in columns:
        return
    copy = path.with_name(f"{path.stem}-backup-{datetime.now():%Y%m%d-%H%M%S}.db")
    backup = sqlite3.connect(copy)
    con.backup(backup)
    backup.close()
    print(f"DB 구조를 새로 바꿉니다. 이전 DB는 {copy.name}에 보관했습니다.", flush=True)
    try:
        con.executescript(
            "BEGIN IMMEDIATE;"
            "ALTER TABLE USER_TB ADD COLUMN phone VARCHAR(13) NULL;"
            "ALTER TABLE USER_TB ADD COLUMN email_verified BOOLEAN NOT NULL DEFAULT 0;"
            "ALTER TABLE USER_TB ADD COLUMN notify_agree BOOLEAN NOT NULL DEFAULT 1;"
            "ALTER TABLE USER_TB ADD COLUMN last_login_at DATETIME NULL;"
            "ALTER TABLE USER_TB ADD COLUMN password_changed_at DATETIME NULL;"
            "ALTER TABLE REPORT_TB RENAME TO REPORT_OLD;"
            + REPORT_TABLE +
            "INSERT INTO REPORT_TB SELECT report_id, user_id, report_category, report_title, report_content,"
            " report_location, report_date, report_status FROM REPORT_OLD;"
            "DROP TABLE REPORT_OLD;"
            "COMMIT;")
    except sqlite3.Error:
        con.rollback()
        raise


def _seed(con):
    pw = "safe1234"
    for uid, name, birth, parent, agree in (
            (ADMIN_ID, "관리자", "1990-01-01", None, 0),
            ("parent1", "보호자", "1975-05-05", None, 0),
            ("child1", "자녀", "2008-03-02", "parent1", 1)):
        con.execute("INSERT INTO USER_TB(user_id, user_pw, user_name, birth_date, email, parents_id, created_at,"
                    " location_agree, parents_accepted, email_verified) VALUES (?,?,?,?,?,?,?,?,?,1)",
                    (uid, hash_pw(pw), name, birth, f"{uid}@example.com", parent, now(), agree,
                     int(parent is not None)))
    if not con.execute("SELECT 1 FROM INFRA_TB LIMIT 1").fetchone():
        # 안양역 주변에 무작위로 만든 가상 좌표. 실제 시설 위치가 아니다.
        rnd = random.Random(7)
        hubs = [(37.4018 + rnd.uniform(-.018, .018), 126.9228 + rnd.uniform(-.022, .022))
                for _ in range(14)]

        def near(spread):
            lat, lng = rnd.choice(hubs)
            return round(rnd.gauss(lat, spread), 7), round(rnd.gauss(lng, spread), 7)
        add_infra(con, CCTV, [near(.004) for _ in range(420)])
        add_infra(con, BELL, [near(.005) for _ in range(90)])
        add_infra(con, POLICE, [near(.006) for _ in range(7)])
        con.execute("PRAGMA user_version = 1")
    con.executemany(
        "INSERT INTO REPORT_TB(user_id, report_category, report_title, report_content,"
        " report_location, report_date, report_status) VALUES (?,?,?,?,?,?,?)",
        [("child1", "가로등 고장", "[샘플] 골목 가로등이 꺼져 있어요", "시연용 샘플 제보입니다.",
          "37.4031000,126.9251000", now(), "대기"),
         ("child1", "방범 사각지대", "[샘플] CCTV가 없는 골목", "시연용 샘플 제보입니다.",
          "37.3992000,126.9203000", now(), "진행")])
