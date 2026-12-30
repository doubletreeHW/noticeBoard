"""시설 배점을 공공데이터로 학습해 score_model.json에 저장한다. (표준 라이브러리만 사용)

1단계 pretext: 한 지점 반경 안의 시설 세 종류 중 하나를 가리고, 나머지 둘의 개수로 맞힌다.
    log(1+n_k) ≈ b_k · Σ_{j≠k} w_j · log(1+n_j)      정답 라벨이 필요 없는 self-supervised 회귀
    w는 세 문제가 함께 쓰는 값이라 "그 시설이 주변 방범 인프라 수준을 얼마나 알려 주는가"가 된다.
2단계 점검: 시군구 범죄 통계로 시설 수와 범죄의 관계를 본다. 배점에는 쓰지 않는다(MODEL.md 참고).

실행: python fetch_data.py  →  python train_score.py
"""
import collections
import csv
import io
import json
import math
import random
import re
import zipfile
from pathlib import Path

import import_data

ROOT = Path(__file__).parent
DATA = ROOT / "data"
TYPES = ("T01", "T02", "T03")
NAMES = ("CCTV", "비상벨", "파출소")
RADII = (100, 200, 300, 500)     # 걸어서 닿는 거리(최대 약 7분)만 후보로 둔다
ANCHORS = 1000                   # 시군마다 뽑는 지점 수
OLD_POINTS = (1, 3, 5)           # 과제1의 배점 (비교용)


def solve(a, b):
    """연립방정식 (가우스 소거)."""
    n = len(a)
    m = [row[:] + [v] for row, v in zip(a, b)]
    for i in range(n):
        p = max(range(i, n), key=lambda r: abs(m[r][i]))
        m[i], m[p] = m[p], m[i]
        for r in range(n):
            if r != i:
                f = m[r][i] / m[i][i]
                m[r] = [x - f * y for x, y in zip(m[r], m[i])]
    return [m[i][n] / m[i][i] for i in range(n)]


def read_json(name):
    return json.loads((DATA / name).read_text(encoding="utf-8"))


# ---------- 1단계: 가린 시설 맞히기 ----------
def gyeonggi_points():
    """세 시설이 모두 어느 정도 공개된 경기도 시군의 (위도, 경도, 시군) 목록."""
    points = [[], [], []]
    for row in import_data.read_rows(DATA / "cctv.csv"):
        if any(p in row["설치목적구분"] for p in import_data.CCTV_PURPOSES):
            try:
                points[0].append((float(row["위도"]), float(row["경도"]), row["제공기관명"].split()[-1]))
            except ValueError:
                pass
    for row in read_json("gg_bell.json"):
        address = (row["refine_road_nm_addr"] or row["refine_lotno_addr"] or "").split()
        if len(address) > 1:
            points[1].append((row["refine_wgs84_lat"], row["refine_wgs84_logt"], address[1]))
    for row in read_json("gg_police.json"):
        if row["refine_wgs84_lat"]:
            points[2].append((row["refine_wgs84_lat"], row["refine_wgs84_logt"], row["sigun_nm"]))
    # '광주시'처럼 다른 지역에도 있는 이름이 섞이지 않게 경기도 좌표만 남긴다
    points = [[p for p in ps if 36.88 < p[0] < 38.32 and 126.35 < p[1] < 127.88] for ps in points]
    counts = [collections.Counter(p[2] for p in ps) for ps in points]
    towns = [t for t in sorted(counts[2]) if counts[0][t] >= 150 and counts[1][t] >= 100]
    return points, towns


def sample_counts(points, towns, seed=0):
    """시군마다 시설 근처의 임의 지점을 뽑아 반경별 시설 수를 센다."""
    rnd = random.Random(seed)
    ky, kx, size = 111_320, 111_320 * math.cos(math.radians(37.4)), max(RADII)
    grids = []
    for ps in points:
        grid = collections.defaultdict(list)
        for lat, lng, _ in ps:
            grid[int(lng * kx // size), int(lat * ky // size)].append((lng * kx, lat * ky))
        grids.append(grid)
    samples = {t: [] for t in towns}
    for town in towns:
        pool = [p for ps in points for p in ps if p[2] == town]
        for _ in range(ANCHORS):
            lat, lng, _t = rnd.choice(pool)
            x, y = lng * kx + rnd.gauss(0, 200), lat * ky + rnd.gauss(0, 200)
            cx, cy = int(x // size), int(y // size)
            near = [[math.hypot(px - x, py - y) for i in (-1, 0, 1) for j in (-1, 0, 1)
                     for px, py in grid.get((cx + i, cy + j), ())] for grid in grids]
            samples[town].append({r: [sum(d <= r for d in ds) for ds in near] for r in RADII})
    return samples


def moments(samples, radius, transform):
    """시군별 평균을 뺀 뒤의 제곱합 행렬. 시군마다 공개율이 달라 평균 차이는 쓰지 않는다."""
    result = {}
    for town, rows in samples.items():
        z = [[transform(v) for v in row[radius]] for row in rows]
        mean = [sum(c) / len(z) for c in zip(*z)]
        z = [[v - m for v, m in zip(row, mean)] for row in z]
        result[town] = [[sum(r[i] * r[j] for r in z) for j in range(3)] for i in range(3)]
    return result


def add(matrices):
    matrices = list(matrices)
    return [[sum(m[i][j] for m in matrices) for j in range(3)] for i in range(3)]


def fit_b(s, w):
    """w를 고정했을 때 각 문제의 최적 b_k."""
    out = []
    for k in range(3):
        js = [j for j in range(3) if j != k]
        out.append(sum(w[j] * s[k][j] for j in js) / sum(w[i] * w[j] * s[i][j] for i in js for j in js))
    return out


def fit(s):
    """세 가지 '가리고 맞히기' 문제를 함께 푸는 w를 교대 최소제곱으로 구한다."""
    w = [1 / math.sqrt(s[k][k]) for k in range(3)]
    for _ in range(300):
        b = fit_b(s, w)
        a = [[sum(b[k] ** 2 * s[i][j] / s[k][k] for k in range(3) if k not in (i, j))
              for j in range(3)] for i in range(3)]
        w = solve(a, [sum(b[k] * s[k][i] / s[k][k] for k in range(3) if k != i) for i in range(3)])
        total = sum(abs(v) for v in w)
        w = [v / total for v in w]
    return w


def ranks(values):
    """순위 (같은 값은 평균 순위)."""
    order = sorted(range(len(values)), key=values.__getitem__)
    result, i = [0.0] * len(values), 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and values[order[j + 1]] == values[order[i]]:
            j += 1
        for k in order[i:j + 1]:
            result[k] = (i + j) / 2
        i = j + 1
    return result


def correlation(a, b):
    ma, mb = sum(a) / len(a), sum(b) / len(b)
    top = sum((x - ma) * (y - mb) for x, y in zip(a, b))
    bottom = math.sqrt(sum((x - ma) ** 2 for x in a) * sum((y - mb) ** 2 for y in b))
    return top / bottom if bottom else 0.0


def held_out_score(samples, radius, transform, fixed=None):
    """한 시군을 빼고 배운 배점으로, 그 시군에서 가린 시설의 '많고 적음'을 맞힌 정도.

    log와 개수 방식을 같은 잣대로 비교하려고 순위 상관을 쓴다. (1이면 완벽, 0이면 무관)
    """
    by_town = moments(samples, radius, transform)
    result = [0.0] * 3
    for town, rows in samples.items():
        w = fixed or fit(add(m for t, m in by_town.items() if t != town))
        counts = [row[radius] for row in rows]
        for k in range(3):
            guess = [sum(w[j] * transform(c[j]) for j in range(3) if j != k) for c in counts]
            result[k] += correlation(ranks(guess), ranks([c[k] for c in counts])) / len(samples)
    return result


def quantile(values, q):
    values = sorted(values)
    return values[min(len(values) - 1, int(q * len(values)))]


def train_pretext():
    points, towns = gyeonggi_points()
    samples = sample_counts(points, towns)
    print(f"학습 시군 {len(towns)}곳: {', '.join(towns)}")
    print("\n[pretext] 가린 시설을 맞힌 정도 (학습에 쓰지 않은 시군의 순위 상관)")
    transforms = {"log(1+개수)": math.log1p, "개수 그대로": float}
    table = {}
    for radius in RADII:
        rows = {name: held_out_score(samples, radius, f) for name, f in transforms.items()}
        rows["기존 1·3·5점"] = held_out_score(samples, radius, float, OLD_POINTS)
        table[radius] = {name: round(sum(r) / 3, 3) for name, r in rows.items()}
        for name, r in rows.items():
            print(f"  {radius}m {name}: 평균 {sum(r) / 3:+.3f}  "
                  + "  ".join(f"{n} {v:+.3f}" for n, v in zip(NAMES, r)))
    radius = max(RADII, key=lambda r: table[r]["log(1+개수)"])
    by_town = moments(samples, radius, math.log1p)
    w = fit(add(by_town.values()))
    if min(w) <= 0:
        raise SystemExit(f"배점이 0 이하로 학습되어 저장하지 않았습니다: {w}")

    rnd = random.Random(1)  # 시군을 다시 뽑아 배점이 얼마나 흔들리는지 본다
    boots = [fit(add(by_town[rnd.choice(towns)] for _ in towns)) for _ in range(300)]
    scores = [sum(a * math.log1p(n) for a, n in zip(w, row[radius]))
              for rows in samples.values() for row in rows]
    scale = 100 / quantile(scores, .95)  # 학습 지점의 상위 5%가 100점이 되게 맞춘다
    points = [round(v * scale, 1) for v in w]
    spread = [[round(quantile([b[k] for b in boots], q) * scale, 1) for q in (.05, .95)] for k in range(3)]
    print(f"\n선택한 반경 {radius}m, 점수 = Σ 배점 × ln(1+개수)")
    for name, p, (low, high) in zip(NAMES, points, spread):
        print(f"  {name}: 배점 {p}  (90% 구간 {low}~{high}), 첫 1개의 점수 {p * math.log(2):.1f}")
    over = sum(b[2] > b[0] for b in boots) / len(boots)
    print(f"  파출소 배점이 CCTV보다 큰 비율: {over:.0%}")
    return {"radius": radius, "points": dict(zip(TYPES, points)),
            "interval90": dict(zip(TYPES, spread)), "pretext_score": table, "towns": towns}


# ---------- 2단계: 범죄 통계로 점검 ----------
SHORT = {"서울특별시": "서울", "부산광역시": "부산", "대구광역시": "대구", "인천광역시": "인천",
         "광주광역시": "광주", "대전광역시": "대전", "울산광역시": "울산", "세종특별자치시": "세종",
         "경기도": "경기", "강원도": "강원", "강원특별자치도": "강원", "충청북도": "충북", "충청남도": "충남",
         "전북특별자치도": "전북", "전라남도": "전남", "경상북도": "경북", "경상남도": "경남",
         "제주특별자치도": "제주"}
MAP_CODE = dict(zip(("11", "21", "22", "23", "24", "25", "26", "29", "31", "32", "33", "34", "35", "36",
                     "37", "38", "39"),
                    ("서울", "부산", "대구", "인천", "광주", "대전", "울산", "세종", "경기", "강원", "충북",
                     "충남", "전북", "전남", "경북", "경남", "제주")))
METRO = {"서울", "부산", "대구", "인천", "광주", "대전", "울산"}
STREET_CRIMES = {"강도", "강간", "유사강간", "강제추행", "기타 강간/강제추행등", "절도범죄", "상해", "폭행",
                 "협박", "공갈", "약취/유인", "손괴"}


def region(sido, name):
    """자료마다 다른 시군구 표기를 (시도, 시군구)로 통일한다. 일반구는 시로 합친다."""
    name = re.sub(r"\s", "", name)
    part = re.match(r"(.+?시)(.+구)$", name)
    name = part.group(1) if part else name
    if sido == "전남광주통합특별시":  # 2026년 통합 이후 표기
        sido = "광주" if name in ("동구", "서구", "남구", "북구", "광산구") else "전남"
    sido = SHORT.get(sido, sido)
    if sido == "세종":
        name = "세종시"
    if sido == "인천" and name in ("서해구", "검단구"):
        name = "서구"
    name = {("부산", "부산진구"): "진구", ("인천", "남구"): "미추홀구"}.get((sido, name), name)
    return ("대구" if name == "군위군" else sido), name


def cp949_rows(name):
    return csv.reader(io.StringIO((DATA / name).read_bytes().decode("cp949", "replace")))


def control_center_cctv():
    """통합관제센터 연계 CCTV 대수 (세 묶음으로 나뉜 엑셀 표)."""
    book = zipfile.ZipFile(DATA / "control_center.xlsx")
    shared = ["".join(re.findall(r"<t[^>]*>([^<]*)", s)) for s in
              re.findall(r"<si>(.*?)</si>", book.read("xl/sharedStrings.xml").decode(), re.S)]
    cells = {}
    for col, row, attr, value in re.findall(
            r'<c r="([A-Z]+)(\d+)"([^>]*)>(?:<f[^>]*>.*?</f>|<f[^>]*/>)?<v>([^<]*)</v>',
            book.read("xl/worksheets/sheet1.xml").decode(), re.S):
        cells[col, int(row)] = shared[int(value)] if 't="s"' in attr else value
    result, sido = {}, None
    for a, b, c in ("BCD", "FGH", "JKL"):
        for i in range(7, 120):
            sido = cells.get((a, i), sido)
            name, value = cells.get((b, i)), cells.get((c, i), "")
            if name and value.isdigit():
                result[region(re.sub(r"\s", "", sido), name)] = int(value)
    return result


def region_table():
    population, crime = collections.Counter(), collections.Counter()
    rows = cp949_rows("population.csv")
    next(rows)
    for row in rows:
        population[region(row[2], row[3])] += int(row[5])
    rows = list(cp949_rows("crime.csv"))
    for col, name in enumerate(rows[0][2:], 2):
        if not name.startswith("외국"):
            parts = ("세종", "세종시") if name.startswith("세종") else name.split()
            crime[region(*parts)] = sum(int(r[col] or 0) for r in rows[1:] if r[1] in STREET_CRIMES)

    area, shapes = collections.Counter(), []
    for f in read_json("sigungu.geojson")["features"]:
        key = region(MAP_CODE[f["properties"]["code"][:2]], f["properties"]["name"])
        g = f["geometry"]
        for poly in g["coordinates"] if g["type"] == "MultiPolygon" else [g["coordinates"]]:
            ring = poly[0]
            xs, ys = [p[0] for p in ring], [p[1] for p in ring]
            twice = sum(p[0] * q[1] - q[0] * p[1] for p, q in zip(ring, ring[1:]))
            area[key] += abs(twice) / 2 * 111.32 ** 2 * math.cos(math.radians(ys[0]))
            shapes.append((min(xs), max(xs), min(ys), max(ys), ring, key))

    def locate(x, y):
        for x0, x1, y0, y1, ring, key in shapes:
            if x0 <= x <= x1 and y0 <= y <= y1:
                inside = False
                for (ax, ay), (bx, by) in zip(ring, ring[1:]):
                    if (ay > y) != (by > y) and x < (bx - ax) * (y - ay) / (by - ay) + ax:
                        inside = not inside
                if inside:
                    return key
        return None

    police, night = collections.Counter(), collections.Counter()
    for lat, lng in import_data.osm_police(DATA / "osm_police.json"):
        police[locate(lng, lat)] += 1
    for e in read_json("osm_night.json")["elements"]:
        c = e.get("center", e)
        night[locate(c["lon"], c["lat"])] += 1
    cctv = control_center_cctv()
    return [(k, crime[k], population[k], area[k], night[k], cctv[k], police[k])
            for k in crime if population[k] and area[k] and k in cctv]


def regress(rows, y):
    """최소제곱 계수와 이분산에 강건한 t값."""
    n, p = len(y), len(rows[0])
    a = [[sum(r[i] * r[j] for r in rows) for j in range(p)] for i in range(p)]
    beta = solve(a, [sum(r[i] * v for r, v in zip(rows, y)) for i in range(p)])
    err = [v - sum(x * b for x, b in zip(r, beta)) for r, v in zip(rows, y)]
    inv = [solve(a, [float(i == j) for i in range(p)]) for j in range(p)]
    se = [math.sqrt(n / (n - p) * sum((sum(inv[j][i] * r[i] for i in range(p)) * e) ** 2
                                      for r, e in zip(rows, err))) for j in range(p)]
    return beta, [b / s for b, s in zip(beta, se)]


def check_crime():
    table = region_table()
    print("\n[점검] 범죄 건수 회귀: 인구·면적·유흥시설·광역시 여부를 통제한 시설 계수(탄력성)")
    result = {}
    for label, keep in (("전국 시군구", lambda r: True), ("도시 지역", lambda r: r[2] / r[3] > 1000),
                        ("경기도", lambda r: r[0][0] == "경기")):
        used = [r for r in table if keep(r)]
        metro = len({r[0][0] in METRO for r in used}) > 1
        x = [[1.0, math.log(r[2]), math.log(r[3]), math.log(r[4] + 1)]
             + ([float(r[0][0] in METRO)] if metro else [])
             + [math.log(r[5]), math.log(r[6] + 1)] for r in used]
        beta, t = regress(x, [math.log(r[1] + 1) for r in used])
        result[label] = {"n": len(used), "CCTV": [round(beta[-2], 3), round(t[-2], 1)],
                         "파출소": [round(beta[-1], 3), round(t[-1], 1)]}
        print(f"  {label}(n={len(used)}): CCTV {beta[-2]:+.3f} (t={t[-2]:+.1f}), "
              f"파출소 {beta[-1]:+.3f} (t={t[-1]:+.1f})")
    return result


if __name__ == "__main__":
    model = train_pretext()
    model["crime_check"] = check_crime()
    (ROOT / "score_model.json").write_text(json.dumps(model, ensure_ascii=False, indent=2) + "\n",
                                           encoding="utf-8")
    print("\nscore_model.json에 저장했습니다. 서버를 다시 시작하면 적용됩니다.")
