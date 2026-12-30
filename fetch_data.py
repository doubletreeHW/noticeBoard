"""공공데이터 파일을 data/ 폴더에 내려받는다. (로그인이나 인증키가 필요 없는 공개 파일)

  python fetch_data.py            전부
  python fetch_data.py crime bell 일부만
"""
import csv
import http.cookiejar
import json
import re
import sys
import urllib.parse
import urllib.request
from pathlib import Path

DATA = Path(__file__).parent / "data"
PORTAL = "https://www.data.go.kr"
STANDARD = {"cctv": "15013094", "bell": "15028206"}          # 전국 표준데이터
FILES = {"crime": "3074462", "population": "15097972"}       # 파일데이터
GYEONGGI = {"gg_police": "DQ2I0RA86JC3Z2M9Q8RZ17985111",      # 경기데이터드림
            "gg_bell": "64I5OUQUMRCWUEZI5WAQ27006963"}
OSM = {"osm_police": '"amenity"="police"',                   # OpenStreetMap (ODbL)
       "osm_night": '"amenity"~"^(bar|pub|nightclub|karaoke_box)$"'}
DIRECT = {"control_center.xlsx": "https://www.safetydata.go.kr/file-info/fileDown?fileSn=10404",
          "sigungu.geojson": "https://raw.githubusercontent.com/southkorea/southkorea-maps/master/"
                             "kostat/2018/json/skorea-municipalities-2018-geo.json"}


def get(url, params=None):
    if params:
        url += "?" + urllib.parse.urlencode(params, doseq=True)
    request = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0", "Referer": PORTAL + "/", "X-Requested-With": "XMLHttpRequest"})
    with urllib.request.urlopen(request, timeout=90) as res:
        return res.read()


def fetch_standard(name):
    """포털 화면의 CSV 버튼과 같은 방식으로 1만 건씩 받아 CSV로 저장한다."""
    pk = STANDARD[name]
    head = json.loads(get(f"{PORTAL}/download/columList.json", {"pk": pk, "ext": "CSV"}))
    table, columns = head["tableVO"], head["columList"]
    rows, page = [], 1
    while len(rows) < head["totalCount"]:
        part = json.loads(get(f"{PORTAL}/download/standard.json", {
            "publicDataPk": pk, "colNmList": table["colNmList"], "totalCount": head["totalCount"],
            "svcTableNm": table["svcTableNm"], "perPage": 10000, "page": page}))
        if not part:
            break
        rows += part
        page += 1
    with open(DATA / f"{name}.csv", "w", encoding="utf-8-sig", newline="") as f:
        out = csv.writer(f)
        out.writerow(c["columNm"] for c in columns)
        out.writerows([r.get(c["columCode"]) or "" for c in columns] for r in rows)
    return f"{len(rows):,}건"


def fetch_file(name):
    pk = FILES[name]
    page = get(f"{PORTAL}/data/{pk}/fileData.do").decode("utf-8", "replace")
    detail = re.search(r"uddi:[0-9a-f-]{36}", page).group(0)
    info = json.loads(get(f"{PORTAL}/tcs/dss/selectFileDataDownload.do", {
        "publicDataPk": pk, "publicDataDetailPk": detail, "fileDetailSn": 1}))
    found = info.get("fileDataRegistVO") or info.get("dataSetFileDetailInfo") or {}
    file_id = info.get("atchFileId") or found.get("atchFileId")
    body = get(f"{PORTAL}/cmm/cmm/fileDownload.do", {
        "atchFileId": file_id, "fileDetailSn": info.get("fileDetailSn") or found.get("fileDetailSn") or 1,
        "insertDataPrcus": "N"})
    if body.lstrip()[:1] == b"<":
        raise ValueError("파일 대신 웹페이지가 내려왔습니다.")
    (DATA / f"{name}.csv").write_bytes(body)
    return f"{len(body):,}바이트"


def fetch_gyeonggi(name):
    site = "https://data.gg.go.kr/portal/data"
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
    opener.addheaders = [("User-Agent", "Mozilla/5.0"), ("X-Requested-With", "XMLHttpRequest")]
    query = {"infId": GYEONGGI[name], "infSeq": 1}
    html = opener.open(f"{site}/service/selectServicePage.do?" + urllib.parse.urlencode(query),
                       timeout=90).read().decode("utf-8", "replace")
    token = re.search(r'name="_csrf" value="([^"]+)"', html).group(1)
    rows, page, pages = [], 1, 1
    while page <= pages:
        form = urllib.parse.urlencode({**query, "_csrf": token, "rows": 1000}).encode()
        part = json.loads(opener.open(f"{site}/sheet/searchSheetData.do?page={page}", form, 90).read())
        rows += part["data"]
        page, pages = page + 1, part["pages"]
    (DATA / f"{name}.json").write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
    return f"{len(rows):,}건"


def fetch_osm(name):
    query = f"[out:json][timeout:100];nwr[{OSM[name]}](33.0,125.8,38.65,131.0);out center qt;"
    request = urllib.request.Request(
        "https://overpass-api.de/api/interpreter", urllib.parse.urlencode({"data": query}).encode(),
        {"User-Agent": "osm-study-script/1.0", "Accept": "*/*"})
    with urllib.request.urlopen(request, timeout=120) as res:
        body = res.read()
    count = len(json.loads(body)["elements"])
    (DATA / f"{name}.json").write_bytes(body)
    return f"{count:,}건"


def fetch_direct(name):
    body = get(DIRECT[name])
    if body[:1] not in (b"P", b"{"):
        raise ValueError("파일 대신 웹페이지가 내려왔습니다.")
    (DATA / name).write_bytes(body)
    return f"{len(body):,}바이트"


SOURCES = {**{n: fetch_standard for n in STANDARD}, **{n: fetch_file for n in FILES},
           **{n: fetch_gyeonggi for n in GYEONGGI}, **{n: fetch_osm for n in OSM},
           **{n: fetch_direct for n in DIRECT}}

if __name__ == "__main__":
    DATA.mkdir(exist_ok=True)
    failed = False
    for name in sys.argv[1:] or SOURCES:
        try:
            print(name, SOURCES[name](name), flush=True)
        except (OSError, ValueError, KeyError, AttributeError) as err:
            failed = True
            print(f"{name} 내려받기 실패: {err!r}", flush=True)
    sys.exit(failed)
