"""방범앱 서버. 실행: python server.py  →  http://localhost:8000"""
import json
import math
import os
import re
import secrets
import smtplib
import sqlite3
import threading
import time
from collections import Counter, defaultdict
from datetime import date, datetime
from email.message import EmailMessage
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import db

HOST = os.environ.get("SAFEAPP_HOST", "127.0.0.1")
PORT = int(os.environ.get("SAFEAPP_PORT", "8000"))
STATIC = Path(__file__).parent / "static"
FILES = {"/": ("index.html", "text/html"), "/app.js": ("app.js", "text/javascript"),
         "/style.css": ("style.css", "text/css")}
MAX_BODY = 1_000_000
MAX_INFRA = 1500          # 한 화면에 내려보낼 최대 시설 수
MAX_SCORE = 100           # 안전점수 만점
ROUTE_RADIUS_M = 50       # 경로에서 이 거리 안에 있는 시설만 점수에 포함
MAX_DETOUR = 1.5          # 최단 경로 대비 허용하는 최대 우회 비율
SESSIONS = {}             # 토큰 → 회원ID (서버를 재시작하면 로그아웃된다)
DUMMY_PW = db.hash_pw("dummy")
LOGIN_WINDOW = 600        # 로그인 실패를 세는 시간(초)
LOGIN_MAX_ID = 5          # 같은 접속지에서 한 아이디로 틀릴 수 있는 횟수
LOGIN_MAX_IP = 50         # 같은 접속지에서 틀릴 수 있는 전체 횟수
ATTEMPTS = {}             # (접속지, 아이디) 또는 (접속지,) → 시도 시각 목록
ATTEMPTS_LOCK = threading.Lock()


class ApiError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


# ---------- 입력 검증 ----------
def text(data, key, label, limit, minimum=1):
    value = data.get(key)
    value = value.strip() if isinstance(value, str) else ""
    if not minimum <= len(value) <= limit:
        raise ApiError(400, f"{label}: {minimum}~{limit}자로 입력해 주세요.")
    return value


def coord(data, lat_key="lat", lng_key="lng"):
    try:
        lat, lng = float(data[lat_key]), float(data[lng_key])
    except (KeyError, TypeError, ValueError):
        raise ApiError(400, "위치 좌표가 올바르지 않습니다.") from None
    if not (-90 <= lat <= 90 and -180 <= lng <= 180):  # NaN도 여기서 걸러진다
        raise ApiError(400, "위치 좌표가 범위를 벗어났습니다.")
    return round(lat, 7), round(lng, 7)


def bbox(query):
    south, west = coord(query, "s", "w")
    north, east = coord(query, "n", "e")
    return south, north, west, east


def need_user(user):
    if not user:
        raise ApiError(401, "로그인이 필요합니다.")
    return user


# ---------- 회원 ----------
def public_user(con, user):
    parent = con.execute("SELECT user_name FROM USER_TB WHERE user_id=?",
                         (user["parents_id"],)).fetchone()
    accepted = bool(parent and user["parents_accepted"])
    return {"id": user["user_id"], "name": user["user_name"], "email": user["email"],
            "parentId": user["parents_id"], "parentAccepted": accepted,
            "parentName": parent[0] if accepted else None,  # 수락 전에는 이름을 알리지 않는다
            "locationAgree": bool(user["location_agree"]),
            "isAdmin": user["user_id"] == db.ADMIN_ID}


def signup(con, user, query, data):
    uid = text(data, "id", "아이디", 20, 4)
    if not re.fullmatch(r"[A-Za-z0-9_]+", uid):
        raise ApiError(400, "아이디는 영문, 숫자, 밑줄만 쓸 수 있습니다.")
    if uid.lower() == db.ADMIN_ID:
        raise ApiError(409, "사용할 수 없는 아이디입니다.")
    password = data.get("password")
    if not isinstance(password, str) or not 8 <= len(password) <= 100:
        raise ApiError(400, "비밀번호: 8~100자로 입력해 주세요.")
    name = text(data, "name", "이름", 20)
    email = text(data, "email", "이메일", 100, 5)
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        raise ApiError(400, "이메일 형식이 올바르지 않습니다.")
    try:
        birth = date.fromisoformat(data.get("birth") or "")
    except (TypeError, ValueError):
        raise ApiError(400, "생년월일을 확인해 주세요.") from None
    if not date(1900, 1, 1) <= birth <= date.today():
        raise ApiError(400, "생년월일을 확인해 주세요.")
    try:
        con.execute("INSERT INTO USER_TB VALUES (?,?,?,?,?,NULL,?,?,0)",
                    (uid, db.hash_pw(password), name, birth.isoformat(), email, db.now(),
                     int(data.get("locationAgree") is True)))
    except sqlite3.IntegrityError:
        raise ApiError(409, "이미 사용 중인 아이디입니다.") from None
    return start_session(con, uid)


def start_session(con, uid):
    token = secrets.token_urlsafe(32)
    SESSIONS[token] = uid
    user = con.execute("SELECT * FROM USER_TB WHERE user_id=?", (uid,)).fetchone()
    return {"user": public_user(con, user), "_cookie": token}


def count_attempt(ip, uid):
    """시도를 먼저 기록하고 한도를 넘었으면 막는다. (동시에 여러 번 보내도 우회할 수 없다)"""
    now = time.monotonic()
    with ATTEMPTS_LOCK:
        for key in list(ATTEMPTS):
            ATTEMPTS[key] = [t for t in ATTEMPTS[key] if now - t < LOGIN_WINDOW]
            if not ATTEMPTS[key]:
                del ATTEMPTS[key]
        for key, limit in (((ip, uid), LOGIN_MAX_ID), ((ip,), LOGIN_MAX_IP)):
            times = ATTEMPTS.get(key, [])
            if len(times) >= limit:
                wait = math.ceil((LOGIN_WINDOW - (now - times[0])) / 60)
                raise ApiError(429, f"로그인 시도가 너무 많습니다. {wait}분 뒤에 다시 시도해 주세요.")
        for key in ((ip, uid), (ip,)):
            ATTEMPTS.setdefault(key, []).append(now)
    return now


def clear_attempts(ip, uid, stamp):
    with ATTEMPTS_LOCK:
        ATTEMPTS.pop((ip, uid), None)
        if stamp in ATTEMPTS.get((ip,), []):
            ATTEMPTS[(ip,)].remove(stamp)


def login(con, user, query, data):
    uid, password = str(data.get("id", ""))[:20], str(data.get("password", ""))[:100]
    stamp = count_attempt(data["_ip"], uid)
    row = con.execute("SELECT user_pw FROM USER_TB WHERE user_id=?", (uid,)).fetchone()
    # 없는 아이디도 같은 시간이 걸리게 해서 가입 여부가 드러나지 않게 한다
    if not db.check_pw(password, row[0] if row else DUMMY_PW) or not row:
        raise ApiError(401, "아이디 또는 비밀번호가 올바르지 않습니다.")
    clear_attempts(data["_ip"], uid, stamp)
    return start_session(con, uid)


def me(con, user, query, data):
    return {"user": public_user(con, user) if user else None,
            "sampleData": db.is_sample(con), "categories": db.CATEGORIES}


def update_me(con, user, query, data):
    uid = need_user(user)["user_id"]
    if "locationAgree" in data:
        con.execute("UPDATE USER_TB SET location_agree=? WHERE user_id=?",
                    (int(data["locationAgree"] is True), uid))
        if data["locationAgree"] is not True:
            forget_locations(con, uid)
    if "parentId" in data:
        parent = str(data["parentId"] or "").strip() or None
        if parent == uid:
            raise ApiError(400, "자기 자신은 보호자로 등록할 수 없습니다.")
        if parent and not con.execute("SELECT 1 FROM USER_TB WHERE user_id=?", (parent,)).fetchone():
            raise ApiError(404, "해당 아이디의 회원이 없습니다.")
        if parent != user["parents_id"]:  # 새 보호자는 다시 수락해야 한다
            con.execute("UPDATE USER_TB SET parents_id=?, parents_accepted=0 WHERE user_id=?",
                        (parent, uid))
            forget_locations(con, uid)
    row = con.execute("SELECT * FROM USER_TB WHERE user_id=?", (uid,)).fetchone()
    return {"user": public_user(con, row)}


def forget_locations(con, uid):
    """동의를 철회하거나 보호자가 바뀌면 지난 위치 기록도 남기지 않는다."""
    con.execute("DELETE FROM LOCATION_TB WHERE regist_id=?", (uid,))


# ---------- 방범 인프라 · 안전점수 ----------
def infra(con, user, query, data):
    rows = con.execute(
        "SELECT type_id, infra_latitude, infra_longitude FROM INFRA_TB"
        " WHERE infra_latitude BETWEEN ? AND ? AND infra_longitude BETWEEN ? AND ?"
        " ORDER BY type_id DESC LIMIT ?", (*bbox(query), MAX_INFRA + 1)).fetchall()
    return {"items": [list(r) for r in rows[:MAX_INFRA]], "truncated": len(rows) > MAX_INFRA}


def areas(con, user, query, data):
    s, n, w, e = bbox(query)
    rows = con.execute(
        "SELECT area_latitude, area_longitude, area_score FROM AREA_SCORE_VW"
        " WHERE area_latitude BETWEEN ? AND ? AND area_longitude BETWEEN ? AND ? LIMIT 3000",
        (s - .01, n, w - .01, e)).fetchall()
    return {"items": [[r[0], r[1], shown_score(r[2])] for r in rows]}


def shown_score(value):
    return min(MAX_SCORE, round(value))


def area_detail(con, user, query, data):
    """누른 지점의 반경 안 시설로 점수를 낸다. (칸으로 세면 경계 양쪽의 점수가 크게 달라진다)"""
    lat, lng = coord(query)
    counts = infra_around(con, lat, lng, db.SCORE_RADIUS_M)
    types, nearest = [], []
    for t in con.execute("SELECT * FROM INFRA_TYPE_TB ORDER BY type_id").fetchall():
        count = counts[t["type_id"]]
        types.append({"type": t["type_id"], "name": t["type_name"], "count": count,
                      "score": round(t["type_point"] * math.log1p(count), 1)})
        found = nearest_infra(con, t["type_id"], lat, lng)
        if found:
            nearest.append({"type": t["type_id"], "name": t["type_name"], **found})
    # 순위는 누른 지점이 속한 1km 칸끼리 비교한다. 칸에 시설이 없으면 순위도 없다.
    total, higher = con.execute(
        "WITH s AS MATERIALIZED (SELECT * FROM AREA_SCORE_VW),"
        " here AS (SELECT area_score FROM s WHERE area_latitude=? AND area_longitude=?)"
        " SELECT COUNT(*), SUM(s.area_score > here.area_score) FROM s, here",
        (db.cell(lat), db.cell(lng))).fetchone()
    return {"score": shown_score(db.score(db.type_points(con), counts)), "maxScore": MAX_SCORE,
            "radius": db.SCORE_RADIUS_M, "types": types, "nearest": nearest,
            "rank": higher + 1 if total else None, "totalAreas": total}


def infra_around(con, lat, lng, radius):
    dlat = radius / 111_000
    dlng = dlat / max(math.cos(math.radians(lat)), .01)
    return Counter(t for t, y, x in con.execute(
        "SELECT type_id, infra_latitude, infra_longitude FROM INFRA_TB"
        " WHERE infra_latitude BETWEEN ? AND ? AND infra_longitude BETWEEN ? AND ?",
        (lat - dlat, lat + dlat, lng - dlng, lng + dlng)) if db.distance_m(lat, lng, y, x) <= radius)


def nearest_infra(con, type_id, lat, lng):
    for pad in (.01, .05, .2):  # 가까운 범위부터 넓혀 가며 찾는다
        rows = con.execute(
            "SELECT infra_latitude, infra_longitude FROM INFRA_TB WHERE type_id=?"
            " AND infra_latitude BETWEEN ? AND ? AND infra_longitude BETWEEN ? AND ?",
            (type_id, lat - pad, lat + pad, lng - pad, lng + pad)).fetchall()
        if rows:
            best = min(rows, key=lambda r: db.distance_m(lat, lng, r[0], r[1]))
            dist = db.distance_m(lat, lng, best[0], best[1])
            # 탐색 사각형 밖에 더 가까운 시설이 있을 수 있으면 한 단계 더 넓힌다
            if dist <= pad * 85_000 or pad == .2:
                return {"lat": best[0], "lng": best[1], "distance": round(dist)}
    return None


# ---------- 안심 경로 ----------
def route_vias(con, user, query, data):
    """출발지~도착지 사이에서 들를 만한 거점(파출소, 시설 밀집 지점)을 고른다."""
    a, b = coord(query, "lat1", "lng1"), coord(query, "lat2", "lng2")
    direct = db.distance_m(*a, *b)
    if direct > 10_000:
        raise ApiError(400, "직선거리 10km 이내의 도보 경로만 찾을 수 있습니다.")
    pad = .004
    rows = con.execute(
        "SELECT i.infra_latitude, i.infra_longitude, t.type_point, i.type_id FROM INFRA_TB i"
        " JOIN INFRA_TYPE_TB t ON t.type_id=i.type_id"
        " WHERE infra_latitude BETWEEN ? AND ? AND infra_longitude BETWEEN ? AND ?",
        (min(a[0], b[0]) - pad, max(a[0], b[0]) + pad,
         min(a[1], b[1]) - pad, max(a[1], b[1]) + pad)).fetchall()

    def reachable(lat, lng):
        return db.distance_m(*a, lat, lng) + db.distance_m(lat, lng, *b) <= direct * 1.3
    blocks = defaultdict(list)  # 약 200m 격자로 묶어 밀집 지점을 찾는다
    for r in rows:
        if reachable(r[0], r[1]):
            blocks[(int(r[0] * 500), int(r[1] * 500))].append(r)
    points = db.type_points(con)
    ranked = sorted(blocks.values(), key=lambda g: -db.score(points, Counter(r[3] for r in g)))
    return {"vias": [list(max(g, key=lambda r: r[2])[:2]) for g in ranked[:3]]}


def route_score(con, user, query, data):
    routes = data.get("routes")
    if not isinstance(routes, list) or not 1 <= len(routes) <= 8:
        raise ApiError(400, "경로 후보가 올바르지 않습니다.")
    points = db.type_points(con)
    results = []
    for route in routes:
        if not isinstance(route, list) or not 2 <= len(route) <= 5000:
            raise ApiError(400, "경로 후보가 올바르지 않습니다.")
        try:
            path = [coord({"lat": p[0], "lng": p[1]}) for p in route]
        except (TypeError, IndexError, KeyError):
            raise ApiError(400, "경로 후보가 올바르지 않습니다.") from None
        length = sum(db.distance_m(*p, *q) for p, q in zip(path, path[1:]))
        if length > 30_000:
            raise ApiError(400, "경로가 너무 깁니다.")
        counts = infra_along(con, path)
        # 1km당 개수로 바꿔야 단순히 길게 돌아가는 경로가 유리해지지 않는다
        per_km = {t: n / max(length / 1000, .1) for t, n in counts.items()}
        results.append({"length": round(length), "counts": counts,
                        "score": round(db.score(points, per_km), 1)})
    shortest = min(range(len(results)), key=lambda i: results[i]["length"])
    limit = results[shortest]["length"] * MAX_DETOUR
    safest = max((i for i, r in enumerate(results) if r["length"] <= limit),
                 key=lambda i: (results[i]["score"], -results[i]["length"]))
    return {"results": results, "shortest": shortest, "safest": safest}


def infra_along(con, path):
    lat0, lng0 = path[0]
    ky, kx = 111_320, 111_320 * math.cos(math.radians(lat0))
    xy = [((lng - lng0) * kx, (lat - lat0) * ky) for lat, lng in path]
    pad, size = .001, ROUTE_RADIUS_M
    lats, lngs = [p[0] for p in path], [p[1] for p in path]
    grid = defaultdict(list)
    for t, lat, lng in con.execute(
            "SELECT type_id, infra_latitude, infra_longitude FROM INFRA_TB"
            " WHERE infra_latitude BETWEEN ? AND ? AND infra_longitude BETWEEN ? AND ?",
            (min(lats) - pad, max(lats) + pad, min(lngs) - pad, max(lngs) + pad)):
        x, y = (lng - lng0) * kx, (lat - lat0) * ky
        grid[(int(x // size), int(y // size))].append((t, x, y))
    counts = {db.CCTV: 0, db.BELL: 0, db.POLICE: 0}
    for (x1, y1), (x2, y2) in zip(xy, xy[1:]):
        dx, dy = x2 - x1, y2 - y1
        sq = dx * dx + dy * dy
        for gx in range(int(min(x1, x2) // size) - 1, int(max(x1, x2) // size) + 2):
            for gy in range(int(min(y1, y2) // size) - 1, int(max(y1, y2) // size) + 2):
                if (gx, gy) not in grid:
                    continue
                rest = []
                for item in grid[(gx, gy)]:
                    t, x, y = item
                    u = max(0, min(1, ((x - x1) * dx + (y - y1) * dy) / sq)) if sq else 0
                    if math.hypot(x - x1 - u * dx, y - y1 - u * dy) <= size:
                        counts[t] += 1  # 센 시설은 격자에서 빼서 중복 집계를 막는다
                    else:
                        rest.append(item)
                grid[(gx, gy)] = rest
    return counts


# ---------- 방범 제보 ----------
def reports(con, user, query, data):
    rows = con.execute("SELECT * FROM REPORT_TB ORDER BY report_id DESC LIMIT 200").fetchall()
    uid = user["user_id"] if user else None
    items = []
    for r in rows:
        lat, lng = map(float, r["report_location"].split(","))
        item = {"id": r["report_id"], "category": r["report_category"], "title": r["report_title"],
                "content": r["report_content"], "lat": lat, "lng": lng, "date": r["report_date"],
                "status": r["report_status"], "mine": r["user_id"] == uid}
        if uid == db.ADMIN_ID:
            item["author"] = r["user_id"]
        items.append(item)
    return {"items": items}


def report_fields(data):
    if data.get("category") not in db.CATEGORIES:
        raise ApiError(400, "카테고리를 선택해 주세요.")
    title = text(data, "title", "제목", 50)
    content = text(data, "content", "내용", 2000)
    lat, lng = coord(data)
    return data["category"], title, content, f"{lat:.7f},{lng:.7f}"


def report_id(data):
    rid = data.get("id")
    if type(rid) is not int or not 0 < rid < 2 ** 63:
        raise ApiError(400, "제보 번호가 올바르지 않습니다.")
    return rid


def add_report(con, user, query, data):
    uid = need_user(user)["user_id"]
    cur = con.execute(
        "INSERT INTO REPORT_TB(user_id, report_category, report_title, report_content,"
        " report_location, report_date) VALUES (?,?,?,?,?,?)",
        (uid, *report_fields(data), db.now()))
    return {"id": cur.lastrowid}


def edit_report(con, user, query, data):
    uid, rid = need_user(user)["user_id"], report_id(data)
    done = con.execute(
        "UPDATE REPORT_TB SET report_category=?, report_title=?, report_content=?, report_location=?"
        " WHERE report_id=? AND user_id=? AND report_status='대기'",
        (*report_fields(data), rid, uid)).rowcount
    if not done:
        refuse_report_change(con, uid, rid)
    return {"ok": True}


def delete_report(con, user, query, data):
    uid, rid = need_user(user)["user_id"], report_id(data)
    done = con.execute(
        "DELETE FROM REPORT_TB WHERE report_id=? AND (? OR (user_id=? AND report_status='대기'))",
        (rid, uid == db.ADMIN_ID, uid)).rowcount
    if not done:
        refuse_report_change(con, uid, rid)
    return {"ok": True}


def refuse_report_change(con, uid, rid):
    row = con.execute("SELECT user_id FROM REPORT_TB WHERE report_id=?", (rid,)).fetchone()
    if not row:
        raise ApiError(404, "제보를 찾을 수 없습니다.")
    if row[0] != uid:
        raise ApiError(403, "본인이 작성한 제보만 바꿀 수 있습니다.")
    raise ApiError(409, "처리가 시작된 제보는 수정하거나 삭제할 수 없습니다.")


def update_report(con, user, query, data):
    if need_user(user)["user_id"] != db.ADMIN_ID:
        raise ApiError(403, "관리자만 처리 상태를 바꿀 수 있습니다.")
    rid, status = report_id(data), data.get("status")
    if status not in db.STATUSES:
        raise ApiError(400, "처리 상태가 올바르지 않습니다.")
    row = con.execute(
        "SELECT r.report_title, r.report_status, u.email FROM REPORT_TB r"
        " JOIN USER_TB u ON u.user_id=r.user_id WHERE report_id=?", (rid,)).fetchone()
    if not row:
        raise ApiError(404, "제보를 찾을 수 없습니다.")
    if row["report_status"] == status:
        return {"mail": "none"}
    con.execute("UPDATE REPORT_TB SET report_status=? WHERE report_id=?", (status, rid))
    con.commit()
    return {"mail": notify(row["email"], row["report_title"], status)}


def notify(to, title, status):
    """처리 상태 메일. SMTP 설정이 없으면 보내지 않고 콘솔에 남긴다."""
    body = f"제보하신 '{title}'의 처리 상태가 '{status}'(으)로 변경되었습니다."
    host = os.environ.get("SMTP_HOST")
    if not host:
        print(f"[메일 미발송 - SMTP 설정 없음] {to}: {body}")
        return "not_configured"
    msg = EmailMessage()
    msg["Subject"] = f"[방범앱] 제보 처리 상태: {status}"
    msg["From"], msg["To"] = os.environ["SMTP_USER"], to
    msg.set_content(body)

    def send():
        try:
            with smtplib.SMTP(host, int(os.environ.get("SMTP_PORT", "587")), timeout=15) as smtp:
                smtp.starttls()
                smtp.login(os.environ["SMTP_USER"], os.environ["SMTP_PASSWORD"])
                smtp.send_message(msg)
        except (OSError, KeyError, smtplib.SMTPException) as err:
            print(f"[메일 발송 실패] {to}: {err}")
    threading.Thread(target=send, daemon=True).start()
    return "queued"


# ---------- 자녀 위치 ----------
def add_location(con, user, query, data):
    need_user(user)
    if not user["location_agree"]:
        raise ApiError(403, "위치 정보 제공에 동의해야 합니다.")
    if not user["parents_id"]:
        raise ApiError(409, "먼저 보호자를 등록해 주세요.")
    if not user["parents_accepted"]:
        raise ApiError(409, "보호자가 아직 요청을 수락하지 않았습니다.")
    lat, lng = coord(data)
    # 그사이 동의나 보호 관계가 바뀌었으면 저장되지 않도록 조건을 한 번 더 건다
    con.execute("INSERT INTO LOCATION_TB(regist_id, child_latitude, child_longitude, timestamp)"
                " SELECT user_id, ?, ?, ? FROM USER_TB WHERE user_id=? AND parents_id=?"
                " AND location_agree=1 AND parents_accepted=1",
                (lat, lng, db.now(), user["user_id"], user["parents_id"]))
    return {"ok": True}


def children(con, user, query, data):
    result, requests = [], []
    for c in con.execute("SELECT user_id, user_name, location_agree, parents_accepted FROM USER_TB"
                         " WHERE parents_id=?", (need_user(user)["user_id"],)).fetchall():
        if not c["parents_accepted"]:
            requests.append({"id": c["user_id"], "name": c["user_name"]})
            continue
        rows = con.execute(
            "SELECT child_latitude, child_longitude, timestamp FROM LOCATION_TB"
            " WHERE regist_id=? AND timestamp>=? ORDER BY location_id DESC LIMIT 30",
            (c["user_id"], db.location_cutoff())).fetchall() if c["location_agree"] else []
        age = (datetime.now() - datetime.fromisoformat(rows[0][2])).total_seconds() if rows else None
        result.append({"id": c["user_id"], "name": c["user_name"], "agree": bool(c["location_agree"]),
                       "trail": [[r[0], r[1]] for r in rows], "time": rows[0][2] if rows else None,
                       "age": age})
    return {"items": result, "requests": requests}


def answer_child(con, user, query, data):
    """보호 요청을 수락하거나, 거절·해제한다."""
    parent, child = need_user(user)["user_id"], str(data.get("id", ""))
    if data.get("accept") is True:
        change = "parents_accepted=1"
    else:
        change = "parents_id=NULL, parents_accepted=0"
    done = con.execute(f"UPDATE USER_TB SET {change} WHERE user_id=? AND parents_id=?",
                       (child, parent)).rowcount
    if not done:
        raise ApiError(404, "보호 요청을 찾을 수 없습니다.")
    if data.get("accept") is not True:
        forget_locations(con, child)
    return {"ok": True}


def purge_loop():
    while True:
        con = db.connect()
        try:
            db.purge_locations(con)
        except sqlite3.Error as err:
            print(f"[위치 기록 정리 실패] {err}")
        finally:
            con.close()
        time.sleep(3600)


ROUTES = {
    ("POST", "/api/signup"): signup, ("POST", "/api/login"): login,
    ("GET", "/api/me"): me, ("PATCH", "/api/me"): update_me,
    ("GET", "/api/infra"): infra, ("GET", "/api/areas"): areas, ("GET", "/api/area"): area_detail,
    ("GET", "/api/route/vias"): route_vias, ("POST", "/api/route/score"): route_score,
    ("GET", "/api/reports"): reports, ("POST", "/api/reports"): add_report,
    ("PATCH", "/api/reports"): update_report, ("PUT", "/api/reports"): edit_report,
    ("DELETE", "/api/reports"): delete_report,
    ("POST", "/api/location"): add_location, ("GET", "/api/children"): children,
    ("PATCH", "/api/children"): answer_child,
}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def handle(self):
        try:
            super().handle()
        except ConnectionError:
            pass  # 브라우저가 탭을 닫으며 연결을 끊은 경우

    def handle_any(self):
        url = urlsplit(self.path)
        try:
            data = self.read_json()
            data["_ip"] = self.client_address[0]
            if self.command == "GET" and url.path in FILES:
                name, kind = FILES[url.path]
                return self.reply(200, (STATIC / name).read_bytes(), f"{kind}; charset=utf-8")
            token = self.token()
            if (self.command, url.path) == ("POST", "/api/logout"):
                SESSIONS.pop(token, None)
                return self.reply_json(200, {"ok": True}, "")
            handler = ROUTES.get((self.command, url.path))
            if not handler:
                raise ApiError(404, "요청한 주소가 없습니다.")
            query = {k: v[0] for k, v in parse_qs(url.query).items()}
            con = db.connect()
            try:
                user = con.execute("SELECT * FROM USER_TB WHERE user_id=?",
                                   (SESSIONS.get(token),)).fetchone()
                with con:
                    result = handler(con, user, query, data)
            finally:
                con.close()
            self.reply_json(200, result, result.pop("_cookie", None))
        except ApiError as err:
            self.reply_json(err.status, {"error": str(err)})
        except ConnectionError:
            pass
        except Exception as err:
            self.log_error("%r", err)
            self.reply_json(500, {"error": "서버 오류가 발생했습니다."})

    do_GET = do_POST = do_PATCH = do_PUT = do_DELETE = handle_any

    def read_json(self):
        try:
            size = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            size = -1
        if not 0 <= size <= MAX_BODY:
            self.close_connection = True
            raise ApiError(413, "요청이 너무 큽니다.")
        raw = self.rfile.read(size)
        if not raw:
            return {}
        try:
            data = json.loads(raw)
        except ValueError:
            data = None
        if not isinstance(data, dict):
            raise ApiError(400, "요청 형식이 올바르지 않습니다.")
        return data

    def token(self):
        morsel = SimpleCookie(self.headers.get("Cookie", "")).get("sid")
        return morsel.value if morsel else None

    def reply_json(self, status, obj, cookie=None):
        self.reply(status, json.dumps(obj, ensure_ascii=False).encode(),
                   "application/json; charset=utf-8", cookie)

    def reply(self, status, body, kind, cookie=None):
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        if cookie is not None:
            age = "" if cookie else "; Max-Age=0"
            self.send_header("Set-Cookie", f"sid={cookie}; Path=/; HttpOnly; SameSite=Strict{age}")
        self.end_headers()
        self.wfile.write(body)

    def log_request(self, code="-", size="-"):
        pass  # 좌표가 담긴 주소가 로그에 남지 않게 한다


if __name__ == "__main__":
    db.init()
    threading.Thread(target=purge_loop, daemon=True).start()
    print(f"방범앱 실행 중: http://localhost:{PORT}  (종료: Ctrl+C)", flush=True)
    try:
        ThreadingHTTPServer((HOST, PORT), Handler).serve_forever()
    except KeyboardInterrupt:
        pass
