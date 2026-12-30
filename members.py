"""회원: 가입, 로그인, 계정 찾기, 내 정보, 기기 관리, 보호 관계, 탈퇴."""
import hashlib
import hmac
import os
import re
import secrets
import sqlite3
from datetime import date

import common
import db
from common import ApiError, coord, need_user, number, text

SESSION_HOURS = 12        # '로그인 유지'를 고르지 않았을 때 마지막 사용 후 유지 시간
KEEP_DAYS = 30            # '로그인 유지' 기간
CODE_MINUTES = 10         # 인증번호 유효 시간
CODE_TRIES = 5            # 인증번호를 틀릴 수 있는 횟수
PROOF_MINUTES = 30        # 인증을 마친 뒤 가입 등을 끝내야 하는 시간
LOGIN_WINDOW = 600        # 로그인 실패를 세는 시간(초)
LOGIN_MAX_ID = 5          # 같은 접속지에서 한 계정으로 틀릴 수 있는 횟수
LOGIN_MAX_IP = 50         # 같은 접속지에서 틀릴 수 있는 전체 횟수
TERMS_VERSION = "2026-12-30"
MINOR_AGE, ADULT_AGE = 14, 19
MAX_CONTACTS, MAX_PLACES, MAX_KIDS = 5, 10, 5
DUMMY_PW = db.hash_pw("dummy")
COMMON_PASSWORDS = {"password1", "qwer1234", "1234qwer", "asdf1234", "abcd1234", "1234abcd", "1q2w3e4r",
                    "1q2w3e4r5t", "a1234567", "a12345678", "abc12345", "qwerty123", "zxcv1234", "iloveyou1"}
PURPOSES = {"signup": "회원가입", "find": "아이디 찾기", "reset": "비밀번호 재설정", "email": "이메일 변경"}


# ---------- 입력 검증 ----------
def new_id(data):
    uid = text(data, "id", "아이디", 20, 4).lower()
    if not re.fullmatch(r"[a-z][a-z0-9_]+", uid):
        raise ApiError(400, "아이디는 영문으로 시작하고 영문, 숫자, 밑줄만 쓸 수 있습니다.")
    return uid


def new_password(data, uid):
    pw = data.get("password")
    if not isinstance(pw, str) or not 8 <= len(pw) <= 64:
        raise ApiError(400, "비밀번호: 8~64자로 입력해 주세요.")
    if not (re.search(r"[A-Za-z]", pw) and re.search(r"[^A-Za-z]", pw)):
        raise ApiError(400, "비밀번호에 영문과 숫자(또는 기호)를 함께 넣어 주세요.")
    if uid.lower() in pw.lower():
        raise ApiError(400, "비밀번호에 아이디를 넣을 수 없습니다.")
    if pw.lower() in COMMON_PASSWORDS:
        raise ApiError(400, "너무 흔한 비밀번호입니다. 다른 비밀번호를 정해 주세요.")
    return pw


def email_of(data):
    email = text(data, "email", "이메일", 100, 5).lower()
    if not re.fullmatch(r"[^@\s,;<>]+@[^@\s,;<>]+\.[^@\s,;<>]+", email):
        raise ApiError(400, "이메일 형식이 올바르지 않습니다.")
    return email


def phone_of(data, required=False):
    digits = re.sub(r"[\s-]", "", str(data.get("phone") or ""))
    if not digits and not required:
        return None
    if not re.fullmatch(r"0\d{8,10}", digits):
        raise ApiError(400, "전화번호를 확인해 주세요.")
    head = 2 if digits.startswith("02") else 3
    return f"{digits[:head]}-{digits[head:-4]}-{digits[-4:]}"


def birth_of(data):
    try:
        birth = date.fromisoformat(data.get("birth") or "")
    except (TypeError, ValueError):
        raise ApiError(400, "생년월일을 확인해 주세요.") from None
    if not date(1900, 1, 1) <= birth <= date.today():
        raise ApiError(400, "생년월일을 확인해 주세요.")
    return birth


def age(birth):
    today, birth = date.today(), date.fromisoformat(str(birth))
    return today.year - birth.year - ((today.month, today.day) < (birth.month, birth.day))


def is_minor(user):
    """만 14세 미만. 보호자가 만든 계정이며 보호 관계와 탈퇴를 보호자가 관리한다."""
    return age(user["birth_date"]) < MINOR_AGE


# ---------- 로그인 상태 ----------
def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def session_user(con, token):
    """쿠키의 토큰으로 회원을 찾는다. DB에는 토큰의 해시만 있어 DB가 유출돼도 로그인할 수 없다."""
    if not token:
        return None
    user = con.execute(
        "SELECT u.*, s.session_id, s.keep_login, s.last_used_at FROM SESSION_TB s"
        " JOIN USER_TB u ON u.user_id=s.user_id WHERE s.token_hash=? AND s.expires_at>?",
        (digest(token), db.now())).fetchone()
    if user and user["last_used_at"] < db.later(minutes=-5):  # 요청마다 쓰지 않도록 5분에 한 번만 갱신한다
        con.execute("UPDATE SESSION_TB SET last_used_at=? WHERE session_id=?", (db.now(), user["session_id"]))
        if not user["keep_login"]:
            con.execute("UPDATE SESSION_TB SET expires_at=? WHERE session_id=?",
                        (db.later(hours=SESSION_HOURS), user["session_id"]))
    return user


def device_name(agent):
    def pick(names, other):
        return next((label for mark, label in names if mark in agent), other)
    system = pick((("iPhone", "iPhone"), ("iPad", "iPad"), ("Android", "Android"), ("Windows", "Windows"),
                   ("Mac OS", "Mac"), ("Linux", "Linux")), "알 수 없는 기기")
    browser = pick((("KAKAOTALK", "카카오톡"), ("Whale", "웨일"), ("SamsungBrowser", "삼성 인터넷"), ("Edg", "Edge"),
                    ("Firefox", "Firefox"), ("Chrome", "Chrome"), ("CriOS", "Chrome"), ("Safari", "Safari")), "")
    return f"{system} · {browser}" if browser else system


def start_session(con, uid, data, keep=False):
    token = secrets.token_urlsafe(32)
    con.execute(
        "INSERT INTO SESSION_TB(token_hash, user_id, device, keep_login, created_at, last_used_at, expires_at)"
        " VALUES (?,?,?,?,?,?,?)",
        (digest(token), uid, device_name(data["_agent"]), int(keep), db.now(), db.now(),
         db.later(days=KEEP_DAYS) if keep else db.later(hours=SESSION_HOURS)))
    con.execute("UPDATE USER_TB SET last_login_at=? WHERE user_id=?", (db.now(), uid))
    return {"user": public_user(con, get_user(con, uid)),
            "_cookie": (token, KEEP_DAYS * 86400 if keep else None)}


def end_sessions(con, uid, keep_session=None):
    con.execute("DELETE FROM SESSION_TB WHERE user_id=? AND session_id IS NOT ?", (uid, keep_session))


def get_user(con, uid):
    return con.execute("SELECT * FROM USER_TB WHERE user_id=?", (uid,)).fetchone()


def public_user(con, user):
    parent = con.execute("SELECT user_name FROM USER_TB WHERE user_id=?", (user["parents_id"],)).fetchone()
    accepted = bool(parent and user["parents_accepted"])
    return {"id": user["user_id"], "name": user["user_name"], "email": user["email"],
            "emailVerified": bool(user["email_verified"]), "phone": user["phone"],
            "birth": user["birth_date"], "joined": user["created_at"][:10],
            "passwordChanged": (user["password_changed_at"] or user["created_at"])[:10],
            "isMinor": is_minor(user), "notifyAgree": bool(user["notify_agree"]),
            "parentId": user["parents_id"], "parentAccepted": accepted,
            "parentName": parent[0] if accepted else None,  # 수락 전에는 이름을 알리지 않는다
            "locationAgree": bool(user["location_agree"]),
            "isAdmin": user["user_id"] == db.ADMIN_ID}


# ---------- 이메일 인증 ----------
def send_code(con, user, query, data):
    purpose, email = data.get("purpose"), email_of(data)
    if purpose not in PURPOSES:
        raise ApiError(400, "인증 목적이 올바르지 않습니다.")
    uid, known = None, True
    if purpose == "email":
        uid = need_user(user)["user_id"]
    elif purpose == "reset":
        uid = str(data.get("id") or "").strip().lower()
        known = con.execute("SELECT 1 FROM USER_TB WHERE user_id=? AND lower(email)=?", (uid, email)).fetchone()
    common.limit(60, "인증번호를 방금 보냈습니다.", (("code-wait", purpose, email), 1))
    common.limit(3600, "인증번호를 너무 많이 요청했습니다.", (("code", email), 5), (("code-ip", data["_ip"]), 20))
    verify_id = secrets.token_urlsafe(24)
    if known:
        code = f"{secrets.randbelow(10 ** 6):06}"
        con.execute("DELETE FROM VERIFY_TB WHERE email=? AND purpose=?", (email, purpose))
        con.execute("INSERT INTO VERIFY_TB(verify_id, purpose, email, user_id, code_hash, created_at, expires_at)"
                    " VALUES (?,?,?,?,?,?,?)", (verify_id, purpose, email, uid, digest(verify_id + code),
                                               db.now(), db.later(minutes=CODE_MINUTES)))
        common.send_mail(email, f"{PURPOSES[purpose]} 인증번호",
                         f"인증번호: {code}\n{CODE_MINUTES}분 안에 입력해 주세요. 직접 요청하지 않았다면 이 메일은"
                         " 무시하고, 누구에게도 번호를 알려주지 마세요.")
    # 아이디와 이메일이 맞지 않아도 똑같이 응답해 가입 여부가 드러나지 않게 한다
    return {"verifyId": verify_id, "minutes": CODE_MINUTES,
            "devMail": "SMTP_HOST" not in os.environ}


def check_code(con, user, query, data):
    verify_id, code = str(data.get("verifyId") or ""), str(data.get("code") or "").strip()
    counted = con.execute(
        "UPDATE VERIFY_TB SET tries=tries+1 WHERE verify_id=? AND verified_at IS NULL AND tries<? AND expires_at>?",
        (verify_id, CODE_TRIES, db.now())).rowcount
    con.commit()  # 틀려도 횟수는 남아야 한다
    row = con.execute("SELECT * FROM VERIFY_TB WHERE verify_id=?", (verify_id,)).fetchone()
    if not counted or not hmac.compare_digest(row["code_hash"], digest(verify_id + code)):
        raise ApiError(400, "인증번호가 맞지 않거나 만료되었습니다. 여러 번 틀렸다면 새 번호를 받아 주세요.")
    con.execute("UPDATE VERIFY_TB SET verified_at=?, expires_at=? WHERE verify_id=?",
                (db.now(), db.later(minutes=PROOF_MINUTES), verify_id))
    if row["purpose"] not in ("signup", "find"):
        return {"ok": True}
    # 이메일 주인임을 확인한 뒤에만 가입된 아이디를 알려준다
    only = " AND email_verified=1" if row["purpose"] == "signup" else ""
    return {"ok": True, "accounts": [{"id": r[0], "joined": r[1][:10]} for r in con.execute(
        f"SELECT user_id, created_at FROM USER_TB WHERE lower(email)=?{only} ORDER BY created_at", (row["email"],))]}


def use_proof(con, data, purpose, uid=None):
    """인증을 마친 기록을 한 번만 쓰고 지운다."""
    row = con.execute("SELECT * FROM VERIFY_TB WHERE verify_id=? AND purpose=? AND verified_at IS NOT NULL"
                      " AND expires_at>?", (str(data.get("verifyId") or ""), purpose, db.now())).fetchone()
    if not row or (uid and row["user_id"] != uid):
        raise ApiError(400, "이메일 인증이 만료되었습니다. 다시 인증해 주세요.")
    con.execute("DELETE FROM VERIFY_TB WHERE verify_id=?", (row["verify_id"],))
    return row


# ---------- 가입과 로그인 ----------
def check_id(con, user, query, data):
    common.limit(60, "확인을 너무 많이 했습니다.", (("id-check", data["_ip"]), 40))
    uid = new_id(data)
    return {"id": uid, "available": uid != db.ADMIN_ID and not get_user(con, uid)}


def log_agreement(con, uid, kind, agreed, by=None):
    """누가 언제 어느 약관에 동의하거나 철회했는지 남긴다."""
    con.execute("INSERT INTO AGREEMENT_TB(user_id, agree_type, agree_version, agreed, agreed_by, agreed_at)"
                " VALUES (?,?,?,?,?,?)", (uid, kind, TERMS_VERSION, int(agreed), by or uid, db.now()))


def create_user(con, uid, password, name, birth, email, **extra):
    row = {"user_id": uid, "user_pw": db.hash_pw(password), "user_name": name, "birth_date": birth.isoformat(),
           "email": email, "created_at": db.now(), "password_changed_at": db.now(), **extra}
    if uid == db.ADMIN_ID:
        raise ApiError(409, "사용할 수 없는 아이디입니다.")
    try:
        con.execute(f"INSERT INTO USER_TB({','.join(row)}) VALUES ({','.join('?' * len(row))})", list(row.values()))
    except sqlite3.IntegrityError as err:
        what = "이미 가입된 이메일입니다." if "email" in str(err) else "이미 사용 중인 아이디입니다."
        raise ApiError(409, what) from None


def signup(con, user, query, data):
    agreed = data.get("agree") if isinstance(data.get("agree"), dict) else {}
    if agreed.get("terms") is not True or agreed.get("privacy") is not True:
        raise ApiError(400, "필수 약관에 동의해 주세요.")
    uid = new_id(data)
    password, name = new_password(data, uid), text(data, "name", "이름", 20)
    birth, phone, location = birth_of(data), phone_of(data), agreed.get("location") is True
    if age(birth) < MINOR_AGE:
        raise ApiError(403, "만 14세 미만은 보호자가 ‘보호’ 화면에서 계정을 만들어 줘야 합니다.")
    proof = use_proof(con, data, "signup")
    create_user(con, uid, password, name, birth, proof["email"], email_verified=1, phone=phone,
                location_agree=int(location))
    for kind, value in (("terms", True), ("privacy", True), ("location", location)):
        log_agreement(con, uid, kind, value)
    return start_session(con, uid, data)


def attempt(ip, uid):
    return common.limit(LOGIN_WINDOW, "로그인 시도가 너무 많습니다.",
                        (("login", ip, uid), LOGIN_MAX_ID), (("login-ip", ip), LOGIN_MAX_IP))


def attempt_ok(ip, uid, stamp):
    common.reset_limit(("login", ip, uid))
    common.forgive(stamp, ("login-ip", ip))


def login(con, user, query, data):
    """아이디 또는 인증된 이메일로 로그인한다."""
    name, password = str(data.get("id", "")).strip()[:100], str(data.get("password", ""))[:100]
    where = "lower(email)=? AND email_verified=1" if "@" in name else "user_id=?"
    row = (con.execute(f"SELECT * FROM USER_TB WHERE {where}", (name.lower(),)).fetchone()
           or get_user(con, name))  # 예전에 대문자로 만든 아이디
    uid = row["user_id"] if row else name.lower()
    stamp = attempt(data["_ip"], uid)
    # 없는 아이디도 같은 시간이 걸리게 해서 가입 여부가 드러나지 않게 한다
    if not db.check_pw(password, row["user_pw"] if row else DUMMY_PW) or not row:
        raise ApiError(401, "아이디(이메일) 또는 비밀번호가 올바르지 않습니다.")
    attempt_ok(data["_ip"], uid, stamp)
    return start_session(con, uid, data, data.get("keep") is True)


def logout(con, user, query, data):
    if user:
        con.execute("DELETE FROM SESSION_TB WHERE session_id=?", (user["session_id"],))
    return {"ok": True, "_cookie": ("", 0)}


def confirm_password(user, data, key="password"):
    """중요한 변경 전에 비밀번호를 다시 확인한다."""
    stamp = attempt(data["_ip"], user["user_id"])
    if not db.check_pw(str(data.get(key) or "")[:100], user["user_pw"]):
        raise ApiError(403, "현재 비밀번호가 올바르지 않습니다.")
    attempt_ok(data["_ip"], user["user_id"], stamp)


def set_password(con, uid, password):
    con.execute("UPDATE USER_TB SET user_pw=?, password_changed_at=? WHERE user_id=?",
                (db.hash_pw(password), db.now(), uid))


def reset_password(con, user, query, data):
    proof = use_proof(con, data, "reset")
    uid = proof["user_id"]
    set_password(con, uid, new_password(data, uid))
    end_sessions(con, uid)  # 누군가 로그인해 있었더라도 모두 내보낸다
    con.commit()
    common.reset_limit(("login", data["_ip"], uid))
    common.send_mail(proof["email"], "비밀번호가 변경되었습니다",
                     f"{uid} 계정의 비밀번호가 재설정되었고 모든 기기에서 로그아웃되었습니다.")
    return {"id": uid}


def change_password(con, user, query, data):
    uid = need_user(user)["user_id"]
    confirm_password(user, data, "current")
    password = new_password(data, uid)
    if password == data["current"]:
        raise ApiError(400, "지금과 다른 비밀번호를 정해 주세요.")
    set_password(con, uid, password)
    end_sessions(con, uid, user["session_id"])
    con.commit()
    common.send_mail(user["email"], "비밀번호가 변경되었습니다",
                     f"{uid} 계정의 비밀번호가 변경되었고 다른 기기에서는 로그아웃되었습니다."
                     " 본인이 아니라면 바로 ‘비밀번호 찾기’로 다시 설정해 주세요.")
    return {"ok": True}


# ---------- 내 정보 ----------
def update_me(con, user, query, data):
    uid = need_user(user)["user_id"]
    if "name" in data:
        con.execute("UPDATE USER_TB SET user_name=? WHERE user_id=?", (text(data, "name", "이름", 20), uid))
    if "phone" in data:
        con.execute("UPDATE USER_TB SET phone=? WHERE user_id=?", (phone_of(data), uid))
    if "notifyAgree" in data:
        con.execute("UPDATE USER_TB SET notify_agree=? WHERE user_id=?", (int(data["notifyAgree"] is True), uid))
    if "locationAgree" in data:
        agree = data["locationAgree"] is True
        if agree != bool(user["location_agree"]):
            log_agreement(con, uid, "location", agree)
        con.execute("UPDATE USER_TB SET location_agree=? WHERE user_id=?", (int(agree), uid))
        if not agree:
            forget_locations(con, uid)
    if "parentId" in data:
        change_parent(con, user, str(data["parentId"] or "").strip().lower() or None)
    return {"user": public_user(con, get_user(con, uid))}


def change_parent(con, user, parent):
    uid = user["user_id"]
    if parent == user["parents_id"]:
        return
    if is_minor(user):
        raise ApiError(403, "만 14세 미만은 보호자를 직접 바꿀 수 없습니다.")
    if parent == uid:
        raise ApiError(400, "자기 자신은 보호자로 등록할 수 없습니다.")
    if parent and not get_user(con, parent):
        raise ApiError(404, "해당 아이디의 회원이 없습니다.")
    # 새 보호자는 다시 수락해야 한다
    con.execute("UPDATE USER_TB SET parents_id=?, parents_accepted=0 WHERE user_id=?", (parent, uid))
    forget_locations(con, uid)


def forget_locations(con, uid):
    """동의를 철회하거나 보호자가 바뀌면 지난 위치 기록도 남기지 않는다."""
    con.execute("DELETE FROM LOCATION_TB WHERE regist_id=?", (uid,))


def change_email(con, user, query, data):
    uid = need_user(user)["user_id"]
    confirm_password(user, data)
    email = use_proof(con, data, "email", uid)["email"]
    try:
        con.execute("UPDATE USER_TB SET email=?, email_verified=1 WHERE user_id=?", (email, uid))
    except sqlite3.IntegrityError:
        raise ApiError(409, "이미 다른 계정에서 쓰는 이메일입니다.") from None
    # 보호자 이메일로 만든 자녀 계정도 새 주소를 쓴다
    con.execute("UPDATE USER_TB SET email=? WHERE parents_id=? AND parents_accepted=1 AND email_verified=0"
                " AND email=?", (email, uid, user["email"]))
    con.commit()
    if user["email"] != email:
        common.send_mail(user["email"], "이메일이 변경되었습니다", f"{uid} 계정의 이메일이 다른 주소로 변경되었습니다."
                         " 본인이 아니라면 바로 비밀번호를 바꿔 주세요.")
    return {"user": public_user(con, get_user(con, uid))}


def withdraw(con, user, query, data):
    uid = need_user(user)["user_id"]
    if uid == db.ADMIN_ID:
        raise ApiError(403, "관리자 계정은 탈퇴할 수 없습니다.")
    if is_minor(user):
        raise ApiError(403, "만 14세 미만의 계정은 보호자가 삭제할 수 있습니다.")
    if any(is_minor(c) for c in con.execute("SELECT * FROM USER_TB WHERE parents_id=?", (uid,)).fetchall()):
        raise ApiError(409, "만 14세 미만 자녀의 계정을 먼저 삭제해 주세요.")
    confirm_password(user, data)
    remove_user(con, uid, data.get("deleteReports") is True)
    return {"ok": True, "_cookie": ("", 0)}


def remove_user(con, uid, with_reports):
    """회원 정보를 지운다. 남기기로 한 제보는 작성자를 알 수 없게 바뀐다. (외래키 SET NULL)"""
    for child in con.execute("SELECT user_id FROM USER_TB WHERE parents_id=?", (uid,)).fetchall():
        forget_locations(con, child[0])
    con.execute("UPDATE USER_TB SET parents_id=NULL, parents_accepted=0 WHERE parents_id=?", (uid,))
    if with_reports:
        con.execute("DELETE FROM REPORT_TB WHERE user_id=?", (uid,))
    con.execute("DELETE FROM VERIFY_TB WHERE user_id=?", (uid,))
    con.execute("DELETE FROM USER_TB WHERE user_id=?", (uid,))


# ---------- 로그인된 기기 ----------
def sessions(con, user, query, data):
    rows = con.execute("SELECT session_id, device, last_used_at FROM SESSION_TB WHERE user_id=? AND expires_at>?"
                       " ORDER BY last_used_at DESC", (need_user(user)["user_id"], db.now())).fetchall()
    return {"items": [{"id": r[0], "device": r[1], "lastUsed": r[2][:16],
                       "current": r[0] == user["session_id"]} for r in rows]}


def close_session(con, user, query, data):
    uid = need_user(user)["user_id"]
    if data.get("others") is True:
        end_sessions(con, uid, user["session_id"])
    else:
        con.execute("DELETE FROM SESSION_TB WHERE session_id=? AND user_id=?", (number(data), uid))
    return {"ok": True}


# ---------- 비상 연락처 · 자주 가는 곳 ----------
def room_for(con, table, uid, most):
    if con.execute(f"SELECT COUNT(*) FROM {table} WHERE user_id=?", (uid,)).fetchone()[0] >= most:
        raise ApiError(409, f"{most}개까지 등록할 수 있습니다.")


def contacts(con, user, query, data):
    return {"items": [dict(r) for r in con.execute(
        "SELECT contact_id AS id, contact_name AS name, contact_phone AS phone FROM CONTACT_TB"
        " WHERE user_id=? ORDER BY contact_id", (need_user(user)["user_id"],))]}


def add_contact(con, user, query, data):
    uid = need_user(user)["user_id"]
    row = (uid, text(data, "name", "이름", 20), phone_of(data, required=True))
    room_for(con, "CONTACT_TB", uid, MAX_CONTACTS)
    con.execute("INSERT INTO CONTACT_TB(user_id, contact_name, contact_phone) VALUES (?,?,?)", row)
    return contacts(con, user, query, data)


def delete_contact(con, user, query, data):
    con.execute("DELETE FROM CONTACT_TB WHERE contact_id=? AND user_id=?",
                (number(data), need_user(user)["user_id"]))
    return contacts(con, user, query, data)


def places(con, user, query, data):
    return {"items": [dict(r) for r in con.execute(
        "SELECT place_id AS id, place_name AS name, place_latitude AS lat, place_longitude AS lng FROM PLACE_TB"
        " WHERE user_id=? ORDER BY place_id", (need_user(user)["user_id"],))]}


def add_place(con, user, query, data):
    uid = need_user(user)["user_id"]
    row = (uid, text(data, "name", "이름", 20), *coord(data))
    room_for(con, "PLACE_TB", uid, MAX_PLACES)
    con.execute("INSERT INTO PLACE_TB(user_id, place_name, place_latitude, place_longitude) VALUES (?,?,?,?)", row)
    return places(con, user, query, data)


def delete_place(con, user, query, data):
    con.execute("DELETE FROM PLACE_TB WHERE place_id=? AND user_id=?", (number(data), need_user(user)["user_id"]))
    return places(con, user, query, data)


# ---------- 보호 관계 ----------
def add_child(con, user, query, data):
    """보호자가 만 14세 미만 자녀의 계정을 만든다. 보호자의 동의가 함께 기록된다."""
    parent = need_user(user)["user_id"]
    if age(user["birth_date"]) < ADULT_AGE:
        raise ApiError(403, "자녀 계정은 성인 보호자만 만들 수 있습니다.")
    if not user["email_verified"]:
        raise ApiError(403, "먼저 ‘내 정보’에서 이메일을 인증해 주세요.")
    if data.get("consent") is not True:
        raise ApiError(400, "법정대리인으로서 동의해 주세요.")
    uid = new_id(data)
    password, name, birth = new_password(data, uid), text(data, "name", "이름", 20), birth_of(data)
    if age(birth) >= MINOR_AGE:
        raise ApiError(400, "만 14세 이상은 직접 가입한 뒤 보호자 요청을 보내면 됩니다.")
    if con.execute("SELECT COUNT(*) FROM USER_TB WHERE parents_id=? AND parents_accepted=1",
                   (parent,)).fetchone()[0] >= MAX_KIDS:
        raise ApiError(409, f"보호하는 사람이 {MAX_KIDS}명 이상이면 새 자녀 계정을 만들 수 없습니다.")
    create_user(con, uid, password, name, birth, user["email"], parents_id=parent, parents_accepted=1,
                location_agree=1)
    for kind in ("terms", "privacy", "location"):
        log_agreement(con, uid, kind, True, parent)
    return {"id": uid}


def delete_child(con, user, query, data):
    parent = need_user(user)["user_id"]
    child = get_user(con, str(data.get("id") or ""))
    if not child or child["parents_id"] != parent or not child["parents_accepted"] or not is_minor(child):
        raise ApiError(404, "삭제할 수 있는 자녀 계정이 아닙니다.")
    confirm_password(user, data)
    remove_user(con, child["user_id"], True)
    return {"ok": True}


def answer_child(con, user, query, data):
    """보호 요청을 수락하거나, 거절·해제한다."""
    parent, child = need_user(user)["user_id"], get_user(con, str(data.get("id", "")))
    if not child or child["parents_id"] != parent:
        raise ApiError(404, "보호 요청을 찾을 수 없습니다.")
    if data.get("accept") is True:
        con.execute("UPDATE USER_TB SET parents_accepted=1 WHERE user_id=? AND parents_id=?",
                    (child["user_id"], parent))
        return {"ok": True}
    if is_minor(child):
        raise ApiError(403, "만 14세 미만 자녀는 보호를 해제할 수 없습니다. 계정 삭제만 할 수 있습니다.")
    con.execute("UPDATE USER_TB SET parents_id=NULL, parents_accepted=0 WHERE user_id=? AND parents_id=?",
                (child["user_id"], parent))
    forget_locations(con, child["user_id"])
    return {"ok": True}


ROUTES = {
    ("POST", "/api/verify/send"): send_code, ("POST", "/api/verify/check"): check_code,
    ("POST", "/api/id-check"): check_id, ("POST", "/api/signup"): signup,
    ("POST", "/api/login"): login, ("POST", "/api/logout"): logout,
    ("POST", "/api/password/reset"): reset_password, ("PUT", "/api/password"): change_password,
    ("PATCH", "/api/me"): update_me, ("DELETE", "/api/me"): withdraw, ("PUT", "/api/email"): change_email,
    ("GET", "/api/sessions"): sessions, ("DELETE", "/api/sessions"): close_session,
    ("GET", "/api/contacts"): contacts, ("POST", "/api/contacts"): add_contact,
    ("DELETE", "/api/contacts"): delete_contact,
    ("GET", "/api/places"): places, ("POST", "/api/places"): add_place, ("DELETE", "/api/places"): delete_place,
    ("POST", "/api/children"): add_child, ("DELETE", "/api/children"): delete_child,
    ("PATCH", "/api/children"): answer_child,
}
