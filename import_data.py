"""공공데이터 파일을 DB에 넣는다. 같은 유형의 기존 데이터는 새 파일로 교체된다.

  python import_data.py cctv   전국CCTV표준데이터.csv
  python import_data.py bell   전국안전비상벨위치표준데이터.csv
  python import_data.py police 경기도지구대파출소현황.xml   (CSV도 가능)
  python import_data.py all    fetch_data.py로 받은 data/ 폴더 전체
"""
import argparse
import collections
import csv
import io
import json
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import coverage
import db

TYPES = {"cctv": db.CCTV, "bell": db.BELL, "police": db.POLICE}
CCTV_PURPOSES = ("방범", "다목적", "어린이")  # 교통단속·쓰레기단속 등은 제외


def read_rows(path):
    raw = Path(path).read_bytes()
    if raw.lstrip(b"\xef\xbb\xbf \r\n\t").startswith(b"<"):
        return [{c.tag: c.text or "" for c in row} for row in ET.fromstring(raw).iter("row")]
    try:
        content = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        content = raw.decode("cp949", errors="replace")
    return list(csv.DictReader(io.StringIO(content)))


def find_column(rows, *names):
    for name in names:
        for column in rows[0]:
            if column and name in column:
                return column
    return None


def osm_police(path):
    """OpenStreetMap에서 지구대·파출소 좌표만 고른다. (치안센터, 경찰서 등은 제외)"""
    for e in json.loads(Path(path).read_text(encoding="utf-8"))["elements"]:
        if re.search(r"(지구대|파출소)$", e.get("tags", {}).get("name", "")):
            c = e.get("center", e)
            yield c["lat"], c["lon"]


def load_all(folder, db_path=None):
    """전국 표준데이터에 경기도 공식 자료와 OpenStreetMap 파출소를 합쳐 넣는다."""
    folder = Path(folder)

    def official(name):
        rows = json.loads((folder / name).read_text(encoding="utf-8"))
        return [(r["refine_wgs84_lat"], r["refine_wgs84_logt"]) for r in rows if r["refine_wgs84_lat"]]
    cctv, _, _, cameras = parse("cctv", folder / "cctv.csv")
    bell = parse("bell", folder / "bell.csv")[0] + official("gg_bell.json")
    police = official("gg_police.json")
    near = {(db.cell(a), db.cell(b)) for a, b in police}
    for lat, lng in osm_police(folder / "osm_police.json"):
        # 공식 자료에 이미 있는 곳(200m 이내)은 중복으로 넣지 않는다
        around = any((db.cell(lat + i), db.cell(lng + j)) in near for i in (-.01, 0, .01) for j in (-.01, 0, .01))
        if not around or all(db.distance_m(lat, lng, *p) > 200 for p in police):
            police.append((lat, lng))
    # 같은 자리(약 1m)에 겹쳐 등록된 행은 하나로 본다
    data = {db.CCTV: cctv, db.BELL: bell, db.POLICE: police}
    data = {t: list({(round(a, 5), round(b, 5)): (round(a, 7), round(b, 7)) for a, b in ps}.values())
            for t, ps in data.items()}
    store(data, db_path, cameras)
    return {t: len(ps) for t, ps in data.items()}


def parse(kind, path, all_cctv=False):
    rows = read_rows(path)
    if not rows:
        raise ValueError("파일에서 데이터 행을 찾지 못했습니다.")
    lat_col = find_column(rows, "위도", "WGS84_LAT")
    lng_col = find_column(rows, "경도", "WGS84_LOGT", "WGS84_LNG")
    if not lat_col or not lng_col:
        raise ValueError(f"위도/경도 컬럼이 없습니다. 컬럼: {list(rows[0])}")
    purpose_col = find_column(rows, "설치목적") if kind == "cctv" and not all_cctv else None

    count_col = find_column(rows, "카메라대수")
    points, filtered, invalid = [], 0, 0
    cameras, seen = collections.Counter(), set()  # 지역별 카메라 대수
    for row in rows:
        if purpose_col and not any(p in (row[purpose_col] or "") for p in CCTV_PURPOSES):
            filtered += 1
            continue
        try:
            lat, lng = float(row[lat_col]), float(row[lng_col])
        except (TypeError, ValueError):
            invalid += 1
            continue
        if 33 <= lat <= 39 and 124 <= lng <= 132:
            points.append((round(lat, 7), round(lng, 7)))
            line = tuple(map(str, row.values()))
            if kind == "cctv" and line not in seen:  # 내용이 똑같은 행은 한 번만 센다
                seen.add(line)
                count = (row[count_col] or "").strip() if count_col else ""
                cameras[coverage.region_at(lat, lng)] += int(count) if count.isdecimal() else 1
        else:
            invalid += 1
    if not points:
        raise ValueError("유효한 좌표가 하나도 없어 기존 데이터를 그대로 두었습니다.")
    return points, filtered, invalid, cameras


def load(kind, path, all_cctv=False, db_path=None):
    points, filtered, invalid, cameras = parse(kind, path, all_cctv)
    store({TYPES[kind]: points}, db_path, cameras)
    return len(points), filtered, invalid


def store(data, db_path=None, cameras=None):
    """{유형ID: 좌표 목록}과 지역별 카메라 대수를 한 번에 교체한다. 도중에 실패하면 기존 데이터가 그대로 남는다."""
    db.init(db_path)
    con = db.connect(db_path)
    try:
        with con:
            if db.is_sample(con):  # 실제 데이터와 가상 데이터가 섞이지 않게 모두 지운다
                con.execute("DELETE FROM INFRA_TB")
            for type_id, points in data.items():
                con.execute("DELETE FROM INFRA_TB WHERE type_id=?", (type_id,))
                db.add_infra(con, type_id, points)
            if db.CCTV in data:
                con.execute("UPDATE REGION_TB SET cctv_open=0")
                con.executemany("UPDATE REGION_TB SET cctv_open=? WHERE region_name=?",
                                [(n, name) for name, n in (cameras or {}).items()])
            con.execute("DELETE FROM AREA_TB WHERE area_id NOT IN (SELECT area_id FROM INFRA_TB)")
            con.execute("PRAGMA user_version = 0")
    finally:
        con.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="공공데이터 가져오기")
    parser.add_argument("kind", choices=[*TYPES, "all"])
    parser.add_argument("file", nargs="?")
    parser.add_argument("--all-cctv", action="store_true", help="방범 외 목적의 CCTV도 포함")
    args = parser.parse_args()
    if args.kind != "all" and not args.file:
        parser.error("파일 이름을 입력해 주세요.")
    try:
        if args.kind == "all":
            counts = load_all(args.file or Path(__file__).parent / "data")
            sys.exit(print("저장:", ", ".join(f"{t} {n:,}건" for t, n in counts.items())))
        added, filtered, invalid = load(args.kind, args.file, args.all_cctv)
    except (OSError, ValueError, ET.ParseError) as err:
        sys.exit(f"가져오기 실패: {err}")
    print(f"{added:,}건 저장 / 목적 제외 {filtered:,}건 / 좌표 오류 {invalid:,}건")
