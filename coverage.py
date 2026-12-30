"""시군구별 CCTV 공개율. 공개율이 낮은 지역은 점수를 매기지 않고 '데이터 부족'으로 표시한다.

공개율 = 공개 파일에 있는 방범용 카메라 대수 ÷ 통합관제센터가 관리하는 카메라 대수

서버는 regions.json(시군구 경계를 약 500m 칸으로 줄인 것과 관제센터 대수)만 읽는다.
다시 만들기: python fetch_data.py  →  python coverage.py
"""
import json
import math
from bisect import bisect_right
from functools import lru_cache
from pathlib import Path

FILE = Path(__file__).parent / "regions.json"
MIN_RATE = 0.5            # 카메라의 절반 이상이 공개된 지역만 점수를 보여준다
STEP, SOUTH = 0.005, 33.0

# 관제센터 자료가 여러 구를 합쳐 한 줄로 적은 곳은 한 지역으로 묶는다
MERGED = {"광주": ("광주광역시 전체", "시통합관제"), "대전": ("대전광역시 전체", "시통합관제"),
          "제주": ("제주도 전체", "도통합관제")}
DAEGU_SHARED = ("중구", "동구", "서구", "남구", "북구", "달서구")


@lru_cache(maxsize=1)
def load():
    data = json.loads(FILE.read_text(encoding="utf-8"))
    return data["regions"], [(row[::2], row[1::2]) for row in data["rows"]]


def totals():
    """{지역 이름: 관제센터 카메라 대수(모르면 None)}"""
    return dict(load()[0])


@lru_cache(maxsize=100_000)
def _at(row, col):
    regions, rows = load()
    if not 0 <= row < len(rows):
        return None
    i = bisect_right(rows[row][0], col) - 1
    index = rows[row][1][i] if i >= 0 else -1
    return regions[index][0] if index >= 0 else None


def region_at(lat, lng):
    """좌표가 속한 지역 이름. 해안처럼 칸의 중심이 바다인 곳은 바로 옆 칸을 본다."""
    row, col = math.floor((lat - SOUTH) / STEP + 1e-9), math.floor(lng / STEP + 1e-9)
    for i, j in ((0, 0), (0, 1), (0, -1), (1, 0), (-1, 0), (1, 1), (1, -1), (-1, 1), (-1, -1)):
        name = _at(row + i, col + j)
        if name:
            return name
    return None


def rates(con):
    """{지역 이름: 공개율}. 관제센터 대수를 모르면 None."""
    return {name: min(1, opened / total) if total else None for name, total, opened in
            con.execute("SELECT region_name, cctv_total, cctv_open FROM REGION_TB")}


def enough(rate):
    return rate is not None and rate >= MIN_RATE


# ---------- regions.json 만들기 ----------
def label(sido, name):
    """train_score.region()의 (시도, 시군구)를 화면에 보여줄 지역 이름으로 바꾼다."""
    if sido in MERGED:
        return MERGED[sido][0]
    if sido == "대구" and name in DAEGU_SHARED:
        return "대구 도심 6개 구"
    return {"세종 세종시": "세종시", "부산 진구": "부산 부산진구"}.get(f"{sido} {name}", f"{sido} {name}")


def build():
    import train_score as t
    known = {}
    for (sido, name), count in t.control_center_cctv().items():
        name = {"연천시": "연천군", "남구(일부통합관제)": "남구"}.get(name, name)  # 자료의 오기와 합산 표기
        if sido not in MERGED or name == MERGED[sido][1]:
            known[label(sido, name)] = count

    names, height = {}, round((38.7 - SOUTH) / STEP)
    spans = [[] for _ in range(height)]
    for f in t.read_json("sigungu.geojson")["features"]:
        key = label(*t.region(t.MAP_CODE[f["properties"]["code"][:2]], f["properties"]["name"]))
        index = names.setdefault(key, len(names))
        g = f["geometry"]
        for polygon in g["coordinates"] if g["type"] == "MultiPolygon" else [g["coordinates"]]:
            crossings = {}
            for ring in polygon:
                for (ax, ay), (bx, by) in zip(ring, ring[1:]):
                    low, high = sorted((ay, by))
                    for row in range(max(0, math.ceil((low - SOUTH) / STEP - .5)),
                                     min(height, math.ceil((high - SOUTH) / STEP - .5))):
                        y = SOUTH + (row + .5) * STEP
                        crossings.setdefault(row, []).append(ax + (y - ay) * (bx - ax) / (by - ay))
            for row, xs in crossings.items():
                xs.sort()
                for x0, x1 in zip(xs[::2], xs[1::2]):
                    first, last = math.ceil(x0 / STEP - .5), math.ceil(x1 / STEP - .5)
                    spans[row].append((first, last, index))
    rows = []
    for items in spans:
        cells = {col: index for first, last, index in items for col in range(first, last)}
        row, previous = [], -1
        for col in sorted(set(cells) | {c + 1 for c in cells}):
            index = cells.get(col, -1)
            if index != previous:
                row += [col, index]
                previous = index
        rows.append(row)
    regions = [[name, known.get(name)] for name in names]
    FILE.write_text(json.dumps({"regions": regions, "rows": rows}, ensure_ascii=False,
                               separators=(",", ":")) + "\n", encoding="utf-8")
    missing = [name for name, total in regions if not total]
    print(f"지역 {len(regions)}곳 저장. 관제센터 대수를 모르는 곳: {', '.join(missing) or '없음'}")
    print(f"지역에 연결하지 않은 관제센터: {', '.join(sorted(set(known) - set(names))) or '없음'}")


if __name__ == "__main__":
    build()
