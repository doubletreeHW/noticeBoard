"""실행: python -m unittest"""
import json
import math
import os
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

TMP = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
os.environ["SAFEAPP_DB"] = str(Path(TMP.name) / "test.db")
os.environ.pop("SMTP_HOST", None)

import db  # noqa: E402
import import_data  # noqa: E402
import server  # noqa: E402
import train_score  # noqa: E402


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
            return res.status, json.loads(res.read())

    def login(self, uid):
        assert self.call("POST", "/api/login", {"id": uid, "password": "safe1234"})[0] == 200
        return self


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
        body = {"id": uid, "password": "safe1234", "name": "테스트", "email": "t@example.com",
                "birth": "2000-01-01", **extra}
        return c, c.call("POST", "/api/signup", body)

    def test_cell_has_no_float_error(self):
        self.assertEqual(db.cell(37.57), 37.57)
        self.assertEqual(db.cell(37.5799999), 37.57)
        self.assertEqual(db.cell(127.29), 127.29)

    def test_signup_login(self):
        c, (status, res) = self.join("newbie")
        self.assertEqual((status, res["user"]["id"]), (200, "newbie"))
        self.assertEqual(self.join("newbie")[1][0], 409)
        self.assertEqual(self.join("Admin")[1][0], 409)
        self.assertEqual(self.join("shortpw", password="1")[1][0], 400)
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
        c, wrong = self.client(), {"id": "target", "password": "wrong"}
        right = {"id": "target", "password": "safe1234"}
        for _ in range(server.LOGIN_MAX_ID - 1):
            self.assertEqual(c.call("POST", "/api/login", wrong)[0], 401)
        self.assertEqual(c.call("POST", "/api/login", right)[0], 200)  # 성공하면 횟수가 초기화된다
        for _ in range(server.LOGIN_MAX_ID):
            self.assertEqual(c.call("POST", "/api/login", wrong)[0], 401)
        self.assertEqual(c.call("POST", "/api/login", right)[0], 429)
        self.client().login("parent1")  # 다른 아이디는 영향을 받지 않는다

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
        c = self.client()
        below, above = (c.call("GET", f"/api/area?lat={lat}&lng=128.005")[1] for lat in (36.00995, 36.01005))
        self.assertEqual(below["score"], above["score"])  # 칸이 바뀌어도 점수는 그대로다
        self.assertIsNone(above["rank"])
        points = db.MODEL["points"]
        self.assertLess(db.score(points, {"T01": 20}), 5 * db.score(points, {"T01": 1}))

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
