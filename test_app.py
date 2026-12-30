"""실행: python -m unittest"""
import json
import math
import os
import re
import sqlite3
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from datetime import date
from pathlib import Path

TMP = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
os.environ["SAFEAPP_DB"] = str(Path(TMP.name) / "test.db")
os.environ.pop("SMTP_HOST", None)

import common  # noqa: E402
import coverage  # noqa: E402
import db  # noqa: E402
import import_data  # noqa: E402
import members  # noqa: E402
import server  # noqa: E402
import train_score  # noqa: E402


MAILS = []  # 보낸 메일 (받는 사람, 제목, 본문)


def fake_mail(to, subject, body):
    MAILS.append((to, subject, body))
    return "not_configured"


common.send_mail = fake_mail


def born(years):
    """오늘 만 years세가 되는 생년월일."""
    today = date.today()
    return date(today.year - years, today.month, min(today.day, 28)).isoformat()


class Client:
    def __init__(self, port):
        self.base, self.cookie = f"http://127.0.0.1:{port}", ""

    def call(self, method, path, body=None):
        req = urllib.request.Request(self.base + path, method=method,
                                     data=None if body is None else json.dumps(body).encode(),
                                     headers={"Cookie": self.cookie})
        try:
            res = urllib.request.urlopen(req)
        except urllib.error.HTTPError as err:
            res = err
        with res:
            if res.headers.get("Set-Cookie"):
                self.cookie = res.headers["Set-Cookie"].split(";")[0]
            self.set_cookie = res.headers.get("Set-Cookie")
            return res.status, json.loads(res.read())

    def verify(self, purpose, email, **extra):
        """인증번호를 받아 입력하고 (verifyId, 응답)을 돌려준다."""
        common.LIMITS.clear()
        sent = self.call("POST", "/api/verify/send", {"purpose": purpose, "email": email, **extra})[1]
        code = re.search(r"\d{6}", MAILS[-1][2]).group(0)
        return sent["verifyId"], self.call("POST", "/api/verify/check",
                                           {"verifyId": sent["verifyId"], "code": code})[1]

    def login(self, uid):
        assert self.call("POST", "/api/login", {"id": uid, "password": "safe1234"})[0] == 200
        return self


def open_all_cctv():
    """모든 지역의 CCTV가 다 공개된 것으로 만든다."""
    con = db.connect()
    with con:
        con.execute("UPDATE REGION_TB SET cctv_open=cctv_total")
    con.close()


class AppTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        db.init()
        cls.httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def client(self):
        return Client(self.httpd.server_address[1])

    def join(self, uid, **extra):
        c = self.client()
        proof, _ = c.verify("signup", extra.pop("email", f"{uid}@test.example").lower())
        agree = {"terms": True, "privacy": True, "location": extra.pop("locationAgree", False)}
        body = {"id": uid, "password": "safe1234", "name": "테스트", "birth": "2000-01-01",
                "verifyId": proof, "agree": agree, **extra}
        return c, c.call("POST", "/api/signup", body)

    def test_cell_has_no_float_error(self):
        self.assertEqual(db.cell(37.57), 37.57)
        self.assertEqual(db.cell(37.5799999), 37.57)
        self.assertEqual(db.cell(127.29), 127.29)

    def test_signup_login(self):
        c, (status, res) = self.join("newbie")
        self.assertEqual((status, res["user"]["id"]), (200, "newbie"))
        self.assertEqual(self.join("newbie", email="other@test.example")[1][0], 409)
        self.assertEqual(self.join("newbie2", email="NEWBIE@test.example")[1][0], 409)  # 이메일 하나에 계정 하나
        self.assertEqual(self.join("Admin")[1][0], 409)
        for bad in ("short1", "onlyletters", "12345678", "qwer1234", "xbadpw_1x"):
            self.assertEqual(self.join("badpw_1", password=bad)[1][0], 400, bad)
        self.assertEqual(self.join("kid_13", birth=born(13))[1][0], 403)
        self.assertEqual(self.join("noagree", agree={"terms": True})[1][0], 400)
        self.assertEqual(self.client().call("POST", "/api/signup", {
            "id": "noverify", "password": "safe1234", "name": "a", "birth": "2000-01-01",
            "agree": {"terms": True, "privacy": True}})[0], 400)
        self.assertEqual(c.call("POST", "/api/login", {"id": "newbie", "password": "x"})[0], 401)
        c.call("POST", "/api/logout", {})
        self.assertIsNone(c.call("GET", "/api/me")[1]["user"])
        con = db.connect()
        self.assertNotIn("safe1234", con.execute("SELECT user_pw FROM USER_TB").fetchone()[0])
        con.close()

    def test_child_location(self):
        kid, _ = self.join("kid_1", locationAgree=False)
        mom, _ = self.join("mom_1")
        stranger, _ = self.join("other_1")
        pos = {"lat": 37.4, "lng": 126.92}
        self.assertEqual(self.client().call("POST", "/api/location", pos)[0], 401)
        self.assertEqual(kid.call("POST", "/api/location", pos)[0], 403)
        kid.call("PATCH", "/api/me", {"locationAgree": True})
        self.assertEqual(kid.call("POST", "/api/location", pos)[0], 409)
        self.assertEqual(kid.call("PATCH", "/api/me", {"parentId": "kid_1"})[0], 400)
        self.assertEqual(kid.call("PATCH", "/api/me", {"parentId": "nobody"})[0], 404)
        self.assertEqual(kid.call("PATCH", "/api/me", {"parentId": "mom_1"})[0], 200)
        # 보호자가 수락하기 전에는 보낼 수도, 볼 수도 없다
        self.assertEqual(kid.call("POST", "/api/location", pos)[0], 409)
        self.assertIsNone(kid.call("GET", "/api/me")[1]["user"]["parentName"])
        self.assertEqual(mom.call("GET", "/api/children")[1],
                         {"items": [], "requests": [{"id": "kid_1", "name": "테스트"}]})
        yes = {"id": "kid_1", "accept": True}
        self.assertEqual(stranger.call("PATCH", "/api/children", yes)[0], 404)
        self.assertEqual(kid.call("PATCH", "/api/children", yes)[0], 404)
        self.assertEqual(mom.call("PATCH", "/api/children", yes)[0], 200)
        self.assertEqual(kid.call("POST", "/api/location", pos)[0], 200)
        self.assertEqual(mom.call("GET", "/api/children")[1]["items"][0]["trail"], [[37.4, 126.92]])
        self.assertEqual(stranger.call("GET", "/api/children")[1]["items"], [])
        kid.call("PATCH", "/api/me", {"locationAgree": False})  # 철회하면 즉시 안 보여야 한다
        self.assertEqual(mom.call("GET", "/api/children")[1]["items"][0]["trail"], [])

        kid.call("PATCH", "/api/me", {"locationAgree": True})  # 다시 동의해도 옛 기록은 없다
        self.assertEqual(mom.call("GET", "/api/children")[1]["items"][0]["trail"], [])
        kid.call("PATCH", "/api/me", {"parentId": "other_1"})  # 보호자를 바꾸면 다시 수락이 필요하다
        self.assertEqual(kid.call("POST", "/api/location", pos)[0], 409)
        self.assertEqual(mom.call("GET", "/api/children")[1]["items"], [])
        stranger.call("PATCH", "/api/children", {"id": "kid_1", "accept": False})
        self.assertIsNone(kid.call("GET", "/api/me")[1]["user"]["parentId"])

    def test_old_locations_are_hidden_and_purged(self):
        con = db.connect()
        with con:
            con.executemany(
                "INSERT INTO LOCATION_TB(regist_id, child_latitude, child_longitude, timestamp)"
                " VALUES ('child1', ?, 126.9, ?)", [(37.1, "2020-01-01 00:00:00"), (37.2, db.now())])
        parent = self.client().login("parent1")
        self.assertEqual(parent.call("GET", "/api/children")[1]["items"][0]["trail"], [[37.2, 126.9]])
        self.assertEqual(db.purge_locations(con), 1)
        self.assertEqual(con.execute("SELECT COUNT(*) FROM LOCATION_TB WHERE regist_id='child1'")
                         .fetchone()[0], 1)
        con.close()

    def test_login_limit(self):
        self.join("target")
        common.LIMITS.clear()
        c, wrong = self.client(), {"id": "target", "password": "wrong"}
        right = {"id": "target", "password": "safe1234"}
        for _ in range(members.LOGIN_MAX_ID - 1):
            self.assertEqual(c.call("POST", "/api/login", wrong)[0], 401)
        self.assertEqual(c.call("POST", "/api/login", right)[0], 200)  # 성공하면 횟수가 초기화된다
        for _ in range(members.LOGIN_MAX_ID):
            self.assertEqual(c.call("POST", "/api/login", wrong)[0], 401)
        self.assertEqual(c.call("POST", "/api/login", right)[0], 429)
        self.client().login("parent1")  # 다른 아이디는 영향을 받지 않는다

    def test_code_is_limited_and_single_use(self):
        c = self.client()
        common.LIMITS.clear()
        ask = {"purpose": "signup", "email": "code@test.example"}
        vid = c.call("POST", "/api/verify/send", ask)[1]["verifyId"]
        code = re.search(r"\d{6}", MAILS[-1][2]).group(0)
        self.assertEqual(c.call("POST", "/api/verify/send", ask)[0], 429)  # 1분에 한 번만
        wrong = "000000" if code != "000000" else "111111"
        for _ in range(members.CODE_TRIES):
            self.assertEqual(c.call("POST", "/api/verify/check", {"verifyId": vid, "code": wrong})[0], 400)
        self.assertEqual(c.call("POST", "/api/verify/check", {"verifyId": vid, "code": code})[0], 400)

        proof, _ = c.verify("signup", "once@test.example")
        body = {"id": "once_1", "password": "safe1234", "name": "a", "birth": "2000-01-01", "verifyId": proof,
                "agree": {"terms": True, "privacy": True}}
        self.assertEqual(c.call("POST", "/api/signup", {**body, "password": "x"})[0], 400)  # 실패하면 다시 쓸 수 있다
        self.assertEqual(c.call("POST", "/api/signup", body)[0], 200)
        self.assertEqual(c.call("POST", "/api/signup", {**body, "id": "once_2"})[0], 400)
        con = db.connect()  # 만료된 번호
        proof, _ = c.verify("signup", "late@test.example")
        with con:
            con.execute("UPDATE VERIFY_TB SET expires_at='2020-01-01 00:00:00' WHERE verify_id=?", (proof,))
        self.assertEqual(c.call("POST", "/api/signup", {**body, "id": "late_1", "verifyId": proof})[0], 400)
        con.close()

    def test_find_id_and_reset_password(self):
        old, _ = self.join("forgot")
        c = self.client()
        self.assertEqual([a["id"] for a in c.verify("find", "forgot@test.example")[1]["accounts"]], ["forgot"])
        self.assertEqual(c.verify("find", "nobody@test.example")[1]["accounts"], [])
        # 아이디와 이메일이 맞지 않으면 같은 응답을 주되 메일은 보내지 않는다
        common.LIMITS.clear()
        count = len(MAILS)
        status, res = c.call("POST", "/api/verify/send", {"purpose": "reset", "id": "forgot", "email": "x@test.example"})
        self.assertEqual((status, set(res), len(MAILS)), (200, {"verifyId", "minutes", "devMail"}, count))
        other, _ = c.verify("find", "forgot@test.example")  # 다른 목적의 인증은 쓸 수 없다
        self.assertEqual(c.call("POST", "/api/password/reset", {"verifyId": other, "password": "brand-new-9"})[0], 400)
        proof, _ = c.verify("reset", "forgot@test.example", id="forgot")
        self.assertEqual(c.call("POST", "/api/password/reset", {"verifyId": proof, "password": "brand-new-9"})[0], 200)
        self.assertIsNone(old.call("GET", "/api/me")[1]["user"])  # 쓰던 기기는 로그아웃된다
        self.assertEqual(c.call("POST", "/api/login", {"id": "forgot", "password": "safe1234"})[0], 401)
        self.assertEqual(c.call("POST", "/api/login", {"id": "Forgot@test.example", "password": "brand-new-9"})[0], 200)

    def test_sessions_and_password_change(self):
        a, _ = self.join("devices")
        b, stranger = self.client(), self.client().login("parent1")
        b.call("POST", "/api/login", {"id": "devices", "password": "safe1234", "keep": True})
        self.assertIn(f"Max-Age={members.KEEP_DAYS * 86400}", b.set_cookie)
        self.assertIn("HttpOnly", b.set_cookie)
        items = a.call("GET", "/api/sessions")[1]["items"]
        self.assertEqual(sorted(s["current"] for s in items), [False, True])
        other = next(s["id"] for s in items if not s["current"])
        stranger.call("DELETE", "/api/sessions", {"id": other})  # 남의 기기는 끊을 수 없다
        self.assertIsNotNone(b.call("GET", "/api/me")[1]["user"])
        a.call("DELETE", "/api/sessions", {"id": other})
        self.assertIsNone(b.call("GET", "/api/me")[1]["user"])
        b.login("devices")
        change = {"current": "wrong", "password": "brand-new-9"}
        self.assertEqual(a.call("PUT", "/api/password", change)[0], 403)
        self.assertEqual(a.call("PUT", "/api/password", {**change, "current": "safe1234"})[0], 200)
        self.assertIsNotNone(a.call("GET", "/api/me")[1]["user"])
        self.assertIsNone(b.call("GET", "/api/me")[1]["user"])
        con = db.connect()
        self.assertNotIn(a.cookie.split("=")[1], [r[0] for r in con.execute("SELECT token_hash FROM SESSION_TB")])
        with con:
            con.execute("UPDATE SESSION_TB SET expires_at='2020-01-01 00:00:00' WHERE user_id='devices'")
        con.close()
        self.assertIsNone(a.call("GET", "/api/me")[1]["user"])

    def test_profile_email_contacts_places(self):
        c, _ = self.join("profile")
        other, _ = self.join("profile2")
        me = c.call("PATCH", "/api/me", {"name": "새이름", "phone": "01012345678"})[1]["user"]
        self.assertEqual((me["name"], me["phone"]), ("새이름", "010-1234-5678"))
        self.assertEqual(c.call("PATCH", "/api/me", {"phone": "123"})[0], 400)
        for email, password, expected in (("new@test.example", "nope", 403), ("profile2@test.example", "safe1234", 409),
                                          ("new@test.example", "safe1234", 200)):
            proof, _ = c.verify("email", email)
            self.assertEqual(c.call("PUT", "/api/email", {"verifyId": proof, "password": password})[0], expected)
        proof, _ = c.verify("email", "steal@test.example")
        self.assertEqual(other.call("PUT", "/api/email", {"verifyId": proof, "password": "safe1234"})[0], 400)

        self.assertEqual(self.client().call("GET", "/api/contacts")[0], 401)
        self.assertEqual(c.call("POST", "/api/contacts", {"name": "엄마", "phone": ""})[0], 400)
        item = c.call("POST", "/api/contacts", {"name": "엄마", "phone": "02-123-4567"})[1]["items"][0]
        self.assertEqual(item["phone"], "02-123-4567")
        other.call("DELETE", "/api/contacts", {"id": item["id"]})
        self.assertEqual(len(c.call("GET", "/api/contacts")[1]["items"]), 1)
        self.assertEqual(c.call("DELETE", "/api/contacts", {"id": item["id"]})[1]["items"], [])
        for i in range(members.MAX_PLACES):
            c.call("POST", "/api/places", {"name": f"곳{i}", "lat": 37.4, "lng": 126.9})
        self.assertEqual(c.call("POST", "/api/places", {"name": "초과", "lat": 37.4, "lng": 126.9})[0], 409)
        self.assertEqual(other.call("GET", "/api/places")[1]["items"], [])

    def test_minor_account_is_managed_by_parent(self):
        mom, _ = self.join("mom_2")
        kid = {"id": "kid_2", "password": "safe1234", "name": "아이", "birth": born(10), "consent": True}
        self.assertEqual(mom.call("POST", "/api/children", {**kid, "consent": False})[0], 400)
        self.assertEqual(mom.call("POST", "/api/children", {**kid, "birth": born(14)})[0], 400)
        teen, _ = self.join("teen_1", birth=born(15))
        self.assertEqual(teen.call("POST", "/api/children", kid)[0], 403)
        self.assertEqual(mom.call("POST", "/api/children", kid)[0], 200)
        child = self.client().login("kid_2")
        self.assertEqual(child.call("POST", "/api/location", {"lat": 37.4, "lng": 126.9})[0], 200)
        self.assertEqual(child.call("PATCH", "/api/me", {"parentId": None})[0], 403)
        self.assertEqual(child.call("DELETE", "/api/me", {"password": "safe1234"})[0], 403)
        self.assertEqual(mom.call("PATCH", "/api/children", {"id": "kid_2", "accept": False})[0], 403)
        self.assertEqual(mom.call("DELETE", "/api/me", {"password": "safe1234"})[0], 409)
        self.assertEqual(teen.call("DELETE", "/api/children", {"id": "kid_2", "password": "safe1234"})[0], 404)
        con = db.connect()
        self.assertEqual({r[0] for r in con.execute("SELECT agreed_by FROM AGREEMENT_TB WHERE user_id='kid_2'")}, {"mom_2"})
        con.close()
        self.assertEqual(mom.call("DELETE", "/api/children", {"id": "kid_2", "password": "bad"})[0], 403)
        self.assertEqual(mom.call("DELETE", "/api/children", {"id": "kid_2", "password": "safe1234"})[0], 200)
        self.assertIsNone(child.call("GET", "/api/me")[1]["user"])

    def test_withdraw(self):
        c, _ = self.join("leaver")
        kid, _ = self.join("kid_3", locationAgree=True)
        kid.call("PATCH", "/api/me", {"parentId": "leaver"})
        c.call("PATCH", "/api/children", {"id": "kid_3", "accept": True})
        kid.call("POST", "/api/location", {"lat": 37.4, "lng": 126.9})
        rid = c.call("POST", "/api/reports", {"category": "기타", "title": "남는 제보", "content": "c",
                                              "lat": 37.4, "lng": 126.9})[1]["id"]
        self.assertEqual(c.call("DELETE", "/api/me", {"password": "bad"})[0], 403)
        self.assertEqual(c.call("DELETE", "/api/me", {"password": "safe1234"})[0], 200)
        self.assertEqual(c.call("GET", "/api/sessions")[0], 401)
        me = kid.call("GET", "/api/me")[1]["user"]
        self.assertEqual((me["parentId"], me["parentAccepted"]), (None, False))
        report = next(r for r in self.client().call("GET", "/api/reports")[1]["items"] if r["id"] == rid)
        self.assertFalse(report["mine"])  # 로그인하지 않은 사람의 제보로 보이면 안 된다
        admin = self.client().login("admin")
        self.assertEqual(admin.call("PATCH", "/api/reports", {"id": rid, "status": "완료"})[1], {"mail": "off"})
        self.assertEqual(admin.call("DELETE", "/api/me", {"password": "safe1234"})[0], 403)
        con = db.connect()
        for table, column in (("USER_TB", "user_id"), ("SESSION_TB", "user_id"), ("AGREEMENT_TB", "user_id")):
            self.assertIsNone(con.execute(f"SELECT 1 FROM {table} WHERE {column}='leaver'").fetchone())
        self.assertIsNone(con.execute("SELECT 1 FROM LOCATION_TB WHERE regist_id='kid_3'").fetchone())
        con.close()

    def test_old_member_db_is_migrated(self):
        path = Path(TMP.name) / "member_old.db"
        con = sqlite3.connect(path)
        con.executescript("""
            CREATE TABLE USER_TB (user_id VARCHAR(20) PRIMARY KEY, user_pw VARCHAR(255) NOT NULL,
              user_name VARCHAR(20) NOT NULL, birth_date DATE NOT NULL, email VARCHAR(100) NOT NULL,
              parents_id VARCHAR(20) NULL REFERENCES USER_TB(user_id) ON DELETE SET NULL, created_at DATETIME NOT NULL,
              location_agree BOOLEAN NOT NULL DEFAULT 0, parents_accepted BOOLEAN NOT NULL DEFAULT 0);
            CREATE TABLE REPORT_TB (report_id INTEGER PRIMARY KEY AUTOINCREMENT,
              user_id VARCHAR(20) NOT NULL REFERENCES USER_TB(user_id), report_category VARCHAR(20) NOT NULL,
              report_title VARCHAR(50) NOT NULL, report_content TEXT NOT NULL, report_location VARCHAR(255) NOT NULL,
              report_date DATETIME NOT NULL, report_status VARCHAR(20) NOT NULL DEFAULT '대기');
            INSERT INTO USER_TB VALUES ('a','x','에이','2000-01-01','same@e.com',NULL,'2025-01-01 00:00:00',1,0),
              ('b','x','비','2000-01-01','same@e.com','a','2025-01-01 00:00:00',1,1);
            INSERT INTO REPORT_TB VALUES (7,'a','기타','제목','내용','37.4,126.9','2025-01-01 00:00:00','진행');""")
        con.close()
        db.init(path)
        db.init(path)  # 두 번 실행해도 문제없다
        con = db.connect(path)
        self.assertEqual([tuple(r) for r in con.execute(
            "SELECT user_id, parents_id, parents_accepted, email_verified, notify_agree FROM USER_TB")],
            [("a", None, 0, 0, 1), ("b", "a", 1, 0, 1)])
        with con:
            con.execute("DELETE FROM USER_TB WHERE user_id='a'")
        self.assertEqual(tuple(con.execute("SELECT report_id, user_id, report_status FROM REPORT_TB").fetchone()),
                         (7, None, "진행"))
        con.close()
        self.assertEqual(len(list(Path(TMP.name).glob("member_old-backup-*.db"))), 1)

    def test_edit_and_delete_report(self):
        c, _ = self.join("writer")
        other, _ = self.join("reader")
        body = {"category": "기타", "title": "t", "content": "c", "lat": 37.4, "lng": 126.9}
        body["id"] = rid = c.call("POST", "/api/reports", body)[1]["id"]
        self.assertEqual(other.call("PUT", "/api/reports", body)[0], 403)
        self.assertEqual(other.call("DELETE", "/api/reports", {"id": rid})[0], 403)
        self.assertEqual(c.call("PUT", "/api/reports", {**body, "title": ""})[0], 400)
        self.assertEqual(c.call("PUT", "/api/reports", {**body, "title": "새 제목"})[0], 200)
        found = [r for r in c.call("GET", "/api/reports")[1]["items"] if r["id"] == rid]
        self.assertEqual(found[0]["title"], "새 제목")
        admin = self.client().login("admin")
        admin.call("PATCH", "/api/reports", {"id": rid, "status": "진행"})
        self.assertEqual(c.call("PUT", "/api/reports", body)[0], 409)
        self.assertEqual(c.call("DELETE", "/api/reports", {"id": rid})[0], 409)
        self.assertEqual(admin.call("DELETE", "/api/reports", {"id": rid})[0], 200)
        self.assertEqual(c.call("DELETE", "/api/reports", {"id": rid})[0], 404)
        self.assertEqual(c.call("DELETE", "/api/reports", {"id": [1]})[0], 400)

    def test_reports(self):
        c, _ = self.join("reporter")
        body = {"category": "가로등 고장", "title": "t", "content": "c", "lat": 37.4, "lng": 126.9}
        self.assertEqual(self.client().call("POST", "/api/reports", body)[0], 401)
        self.assertEqual(c.call("POST", "/api/reports", {**body, "category": "x"})[0], 400)
        self.assertEqual(c.call("POST", "/api/reports", {**body, "lat": "nan"})[0], 400)
        rid = c.call("POST", "/api/reports", body)[1]["id"]
        change = {"id": rid, "status": "완료"}
        self.assertEqual(c.call("PATCH", "/api/reports", change)[0], 403)
        admin = self.client().login("admin")
        self.assertEqual(admin.call("PATCH", "/api/reports", change), (200, {"mail": "not_configured"}))
        mine = next(r for r in c.call("GET", "/api/reports")[1]["items"] if r["id"] == rid)
        self.assertEqual((mine["status"], mine["mine"]), ("완료", True))
        self.assertNotIn("author", mine)

    def test_import_score_and_route(self):
        folder = Path(TMP.name)
        head = "관리기관명,설치목적구분,WGS84위도,WGS84경도\n"
        (folder / "c.csv").write_bytes((
            head + "a,생활방범,35.1001,129.0001\na,생활방범,35.1002,129.0050\n"
            "a,쓰레기단속,35.1003,129.0003\na,생활방범,,\n").encode("cp949"))
        (folder / "b.csv").write_text("위도,경도\n35.1050,129.0050\n", encoding="utf-8-sig")
        (folder / "p.xml").write_text(
            "<r><head/><row><REFINE_WGS84_LAT>35.1051</REFINE_WGS84_LAT>"
            "<REFINE_WGS84_LOGT>129.0051</REFINE_WGS84_LOGT></row></r>", encoding="utf-8")
        self.assertEqual(import_data.load("cctv", folder / "c.csv"), (2, 1, 1))
        import_data.load("bell", folder / "b.csv")
        import_data.load("police", folder / "p.xml")
        import_data.load("police", folder / "p.xml")  # 다시 넣어도 중복되지 않는다
        open_all_cctv()
        c = self.client()
        self.assertFalse(c.call("GET", "/api/me")[1]["sampleData"])
        cctv, bell, police = (db.MODEL["points"][t] for t in ("T01", "T02", "T03"))
        area = c.call("GET", "/api/area?lat=35.105&lng=129.005")[1]
        self.assertEqual([t["count"] for t in area["types"]], [0, 1, 1])  # CCTV는 500m 밖
        self.assertEqual((area["score"], area["rank"]), (round((bell + police) * math.log(2)), 1))
        self.assertEqual(area["nearest"][1]["distance"], 0)
        self.assertEqual(c.call("GET", "/api/area?lat=36&lng=128")[1]["score"], 0)
        box = "s=35&w=128.9&n=35.2&e=129.1"
        self.assertEqual(len(c.call("GET", f"/api/infra?{box}")[1]["items"]), 4)
        self.assertEqual(c.call("GET", f"/api/areas?{box}")[1]["items"], [
            [35.1, 129.0, round(cctv * math.log(3) + (bell + police) * math.log(2))]])
        plain = [[35.1030, 129.0], [35.1030, 129.01]]
        safe = [[35.1030, 129.0], [35.1050, 129.0050], [35.1030, 129.01]]
        far = [[35.1030, 129.0], [35.1050, 129.0050], [35.13, 129.0050], [35.1030, 129.01]]
        res = c.call("POST", "/api/route/score", {"routes": [plain, safe, far]})[1]
        self.assertEqual((res["shortest"], res["safest"]), (0, 1))
        self.assertEqual(res["results"][1]["counts"], {"T01": 0, "T02": 1, "T03": 1})
        self.assertEqual(c.call("POST", "/api/route/score", {"routes": [[1, 2]]})[0], 400)
        vias = c.call("GET", "/api/route/vias?lat1=35.103&lng1=129&lat2=35.103&lng2=129.01")
        self.assertEqual(vias[1]["vias"][0], [35.1051, 129.0051])

    def test_score_is_smooth_and_saturates(self):
        con = db.connect()
        with con:  # 칸 경계(위도 36.01) 바로 아래에 몰려 있는 CCTV 20대
            db.add_infra(con, db.CCTV, [(36.0099, 128.005 + i / 1e5) for i in range(20)])
        con.close()
        open_all_cctv()
        c = self.client()
        below, above = (c.call("GET", f"/api/area?lat={lat}&lng=128.005")[1] for lat in (36.00995, 36.01005))
        self.assertEqual(below["score"], above["score"])  # 칸이 바뀌어도 점수는 그대로다
        self.assertIsNone(above["rank"])
        points = db.MODEL["points"]
        self.assertLess(db.score(points, {"T01": 20}), 5 * db.score(points, {"T01": 1}))

    def test_region_lookup(self):
        for lat, lng, name in ((37.4979, 127.0276, "서울 서초구"), (37.4018, 126.9228, "경기 안양시"),
                               (35.15, 126.85, "광주광역시 전체"), (35.87, 128.6, "대구 도심 6개 구"),
                               (37.0, 130.0, None), (10, 10, None), (80, -170, None)):
            self.assertEqual(coverage.region_at(lat, lng), name)
        self.assertTrue(all(coverage.totals().values()))
        self.assertEqual([coverage.enough(r) for r in (None, 0, .499, .5, 1)], [False, False, False, True, True])

    def test_score_is_hidden_where_data_is_missing(self):
        spot, other = (34.311, 126.755), (37.4979, 127.0276)  # 완도군, 서초구
        need = math.ceil(coverage.totals()["전남 완도군"] * coverage.MIN_RATE)
        path = Path(TMP.name) / "count.csv"
        c = self.client()

        def load(cameras):
            path.write_text("설치목적구분,카메라대수,위도,경도\n"
                            f"생활방범,{cameras},{spot[0]},{spot[1]}\n" * 2  # 똑같은 행은 한 번만 센다
                            + f"쓰레기단속,9999,{spot[0]},{spot[1]}\n"
                            f"생활방범,1,{other[0]},{other[1]}\n", encoding="utf-8-sig")
            import_data.load("cctv", path)
            return [c.call("GET", f"/api/area?lat={lat}&lng={lng}")[1] for lat, lng in (spot, other)]

        low, _ = load(need - 1)
        self.assertEqual((low["score"], low["rank"], low["region"]["name"]), (None, None, "전남 완도군"))
        self.assertEqual((low["types"][0]["count"], low["types"][0]["score"]), (2, None))  # 개수는 그대로 보여준다
        high, seocho = load(need)
        self.assertGreater(high["score"], 0)
        self.assertEqual((high["rank"], high["totalAreas"]), (1, sum(
            1 for a in self.cells() if coverage.region_at(a[0] + .005, a[1] + .005) == "전남 완도군")))
        self.assertIsNone(seocho["score"])
        items = c.call("GET", "/api/areas?s=37.49&w=127.02&n=37.5&e=127.03")[1]["items"]
        self.assertEqual([i[2] for i in items if i[:2] == [37.49, 127.02]], [None])

        def route(lat, lng):
            line = [[lat, lng], [lat + .001, lng]]
            return c.call("POST", "/api/route/score", {"routes": [line]})[1]["lowData"]
        self.assertEqual((route(*spot), route(*other)), ([], ["서울 서초구"]))
        self.assertIsNone(c.call("GET", "/api/area?lat=37&lng=130")[1]["region"]["name"])

    def cells(self):
        con = db.connect()
        rows = [tuple(r) for r in con.execute("SELECT area_latitude, area_longitude FROM AREA_TB")]
        con.close()
        return rows

    def test_sample_data_is_not_hidden(self):
        path = Path(TMP.name) / "sample.db"
        db.init(path)
        con = db.connect(path)
        area = server.area_detail(con, None, {"lat": "37.4018", "lng": "126.9228"}, {})
        con.close()
        self.assertGreater(area["score"], 0)
        self.assertIsNone(area["region"])

    def test_existing_db_gets_new_points_and_view(self):
        path = Path(TMP.name) / "old.db"
        con = db.connect(path)
        con.executescript(
            "CREATE TABLE INFRA_TYPE_TB (type_id VARCHAR(5) PRIMARY KEY, type_name VARCHAR(20) NOT NULL UNIQUE,"
            " type_point INT NOT NULL); INSERT INTO INFRA_TYPE_TB VALUES ('T01','CCTV',1),('T03','파출소',5);"
            "CREATE VIEW AREA_SCORE_VW AS SELECT 1 AS area_score;")
        con.close()
        db.init(path)
        con = db.connect(path)
        self.assertEqual(db.type_points(con), db.MODEL["points"])
        self.assertGreater(con.execute("SELECT MAX(area_latitude) FROM AREA_SCORE_VW").fetchone()[0], 37)
        con.close()

    def test_pretext_fit_recovers_weights(self):
        # 숨은 요인 하나가 세 시설 수를 정할 때 최적 가중치는 (요인 계수 / 잡음 분산)에 비례한다
        load, noise = (1.0, .5, .8), (1.0, 2.0, .5)
        s = [[load[i] * load[j] + (noise[i] if i == j else 0) for j in range(3)] for i in range(3)]
        w = train_score.fit(s)
        self.assertAlmostEqual(w[1] / w[0], .25, 4)
        self.assertAlmostEqual(w[2] / w[0], 1.6, 4)


if __name__ == "__main__":
    unittest.main()
