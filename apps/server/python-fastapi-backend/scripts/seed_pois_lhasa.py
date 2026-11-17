"""拉萨 POI 地名库灌库 — OSM GeoPackage + 百度 POI → st_risk.pois

自然语言里的"去色拉寺巡检"必须先落到真实地名才敢给坐标。本脚本把两份
本地数据合成一张地名表：

    数据源 1  D:/西藏/planet_89.753,29.246_92.610,31.044-geopackage/…gpkg
              OSM 导出包：points（含 name）+ multipolygons（地标多为面，
              如布达拉宫、大昭寺、罗布林卡，取外环质心）
    数据源 2  D:/西藏/_work/baidu_poi.csv
              374 条百度 POI（已 GCJ-02 → WGS84），补 OSM 缺失的酒店/学校/医院

产物：`pois` 一张表（见 alembic e7b2c48d1a90），运行期只读。

匹配口径（Node 侧 `poi.repo.ts` 必须用同一套 normalize）：
    norm(name) = NFKC → 小写 → 去掉所有非 [中文/字母/数字] 字符
    core(name) = 第一个括号之前的部分，再 norm
    别名      = alt_name / name:zh / old_name（分号分隔） + core(name)

用法：
    python scripts/seed_pois_lhasa.py                # 幂等 upsert
    python scripts/seed_pois_lhasa.py --dry-run      # 只统计不写库
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import math
import re
import sqlite3
import struct
import sys
import time
import unicodedata
from pathlib import Path

import asyncpg

BACKEND_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_ROOT))

from src.utils.config import get_settings

DEFAULT_GPKG = Path(
    "D:/西藏/planet_89.753,29.246_92.610,31.044-geopackage/"
    "planet_89.753,29.246_92.610,31.044.gpkg"
)
DEFAULT_CSV = Path("D:/西藏/_work/baidu_poi.csv")

#: 这些 amenity 太碎（路灯/垃圾桶/停车位），当地名用会把"附近"匹配歪
NOISE_AMENITY = {
    "parking", "parking_space", "parking_entrance", "bench", "waste_basket",
    "waste_disposal", "drinking_water", "toilets", "shelter", "bicycle_parking",
    "charging_station", "vending_machine", "fountain", "clock", "post_box",
    "recycling", "bbq", "smoking_area", "watering_place", "hunting_stand",
}
#: 无名字义的 highway 点
NOISE_HIGHWAY = {
    "crossing", "traffic_signals", "street_lamp", "stop", "give_way", "turning_circle",
    "speed_camera", "milestone", "bus_stop", "entrance", "elevator", "steps",
}
CATEGORY_COLUMNS = (
    "tourism", "historic", "amenity", "shop", "office", "leisure",
    "railway", "aeroway", "man_made", "building",
)
#: 面要素需排除的"非地点"标签
SKIP_POLY_KEYS = ("boundary", "admin_level", "landuse", "natural", "geological", "military")
CSV_CATEGORY = {
    "temple": "temple", "hotel": "hotel", "school": "school", "hospital": "hospital",
    "mall": "mall", "retail": "shop", "gov": "government", "office": "office",
    "industrial": "industrial", "public": "public", "transport": "transport",
}

_CJK = re.compile(r"[\u4e00-\u9fff]")
_KEEP = re.compile(r"[^0-9a-z\u4e00-\u9fff]+")


def log(msg: str) -> None:
    print(f"  [{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def norm(s: str | None) -> str:
    """归一化：NFKC → 小写 → 只留中文/字母/数字（去掉藏文、标点、空格）"""
    if not s:
        return ""
    s = unicodedata.normalize("NFKC", str(s)).lower()
    return _KEEP.sub("", s)


def core(s: str | None) -> str:
    """括号前的核心名：7天优品酒店(拉萨大昭寺店) → 7天优品酒店"""
    if not s:
        return ""
    s = unicodedata.normalize("NFKC", str(s))
    for sep in ("(", "（"):
        i = s.find(sep)
        if i > 0:
            s = s[:i]
    return s


def is_cjk_name(s: str | None) -> bool:
    return bool(s) and bool(_CJK.search(s))


# ── GPKG 几何 ────────────────────────────────────────────────


def _wkb(blob: bytes) -> bytes:
    """剥掉 GPKG 头（magic 2 + version 1 + flags 1 + srid 4 + envelope）"""
    flags = blob[3]
    env = (flags >> 1) & 0x07
    header = 8 + [0, 32, 48, 48, 64][env]
    return blob[header:]


def _read_point(buf: bytes, off: int = 0) -> tuple[float, float, int]:
    bo = "<" if buf[off] == 1 else ">"
    typ = struct.unpack(bo + "I", buf[off + 1:off + 5])[0]
    if typ == 1:  # Point
        x, y = struct.unpack(bo + "dd", buf[off + 5:off + 21])
        return x, y, off + 21
    # PointZ 等：跳过 z（WKB 里 PointZ 的 type 带 0x80000000 位）
    if typ & 0x80000000 or typ in (1001, 1002, 1003):
        x, y = struct.unpack(bo + "dd", buf[off + 5:off + 21])
        return x, y, off + 29
    raise ValueError(f"unsupported wkb point type {typ}")


def _ring_centroid(pts: list[tuple[float, float]]) -> tuple[float, float, float]:
    """多边形外环的面积质心；退化（面积≈0）时取顶点均值"""
    area = cx = cy = 0.0
    n = len(pts)
    for i in range(n):
        x0, y0 = pts[i]
        x1, y1 = pts[(i + 1) % n]
        cross = x0 * y1 - x1 * y0
        area += cross
        cx += (x0 + x1) * cross
        cy += (y0 + y1) * cross
    area *= 0.5
    if abs(area) < 1e-12:
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        return sum(xs) / n, sum(ys) / n, 0.0
    return cx / (6 * area), cy / (6 * area), abs(area)


def geom_representative(blob: bytes) -> tuple[float, float] | None:
    """从 GPKG blob 里取代表点（点直接取，面取最大环质心）"""
    buf = _wkb(blob)
    bo = "<" if buf[0] == 1 else ">"
    typ = struct.unpack(bo + "I", buf[1:5])[0] & 0x0FFFFFFF
    if typ == 1:
        x, y, _ = _read_point(buf)
        return x, y
    if typ == 3:  # Polygon: numRings, 每环 numPoints + 点序列
        off = 5
        nrings = struct.unpack(bo + "I", buf[off:off + 4])[0]
        off += 4
        best: tuple[float, float, float] | None = None
        for _ in range(nrings):
            npts = struct.unpack(bo + "I", buf[off:off + 4])[0]
            off += 4
            pts = []
            for _ in range(npts):
                x, y = struct.unpack(bo + "dd", buf[off:off + 16])
                off += 16
                pts.append((x, y))
            if len(pts) >= 3:
                c = _ring_centroid(pts)
                if best is None or c[2] > best[2]:
                    best = c
        return (best[0], best[1]) if best else None
    if typ == 6:  # MultiPolygon
        off = 5
        npoly = struct.unpack(bo + "I", buf[off:off + 4])[0]
        off += 4
        best = None
        for _ in range(npoly):
            # 每个子多边形又是一段完整 WKB
            sub_bo = "<" if buf[off] == 1 else ">"
            sub_typ = struct.unpack(sub_bo + "I", buf[off + 1:off + 5])[0] & 0x0FFFFFFF
            if sub_typ != 3:
                return None
            start = off
            off += 5
            nrings = struct.unpack(sub_bo + "I", buf[off:off + 4])[0]
            off += 4
            for ri in range(nrings):
                npts = struct.unpack(sub_bo + "I", buf[off:off + 4])[0]
                off += 4
                pts = []
                for _ in range(npts):
                    x, y = struct.unpack(sub_bo + "dd", buf[off:off + 16])
                    off += 16
                    pts.append((x, y))
                if ri == 0 and len(pts) >= 3:
                    c = _ring_centroid(pts)
                    if best is None or c[2] > best[2]:
                        best = c
            del start
        return (best[0], best[1]) if best else None
    return None


def parse_hstore(s: str | None) -> dict[str, str]:
    """OSM other_tags 的 hstore 文本 → dict（只做本脚本需要的浅解析）"""
    if not s:
        return {}
    out: dict[str, str] = {}
    for m in re.finditer(r'"([^"]+)"=>"([^"]*)"', s):
        out[m.group(1)] = m.group(2)
    return out


def pick_category(tags: dict[str, str]) -> str | None:
    if tags.get("amenity") in NOISE_AMENITY:
        return None
    hw = tags.get("highway")
    if hw in NOISE_HIGHWAY:
        return None
    for col in CATEGORY_COLUMNS:
        v = tags.get(col)
        if not v:
            continue
        if v == "yes" and col in ("historic", "building"):
            continue  # historic=yes 没说是什么，退到下一个标签
        return v
    if hw in ("pedestrian", "living_street"):
        return "street"
    if tags.get("place"):
        return "place"
    return None


def collect_aliases(name: str, tags: dict[str, str]) -> list[str]:
    raw: list[str] = []
    for key in ("alt_name", "alt_name:zh", "name:zh", "old_name", "official_name"):
        if tags.get(key):
            raw.extend(tags[key].split(";"))
    raw.append(core(name))
    seen: set[str] = set()
    out: list[str] = []
    full = norm(name)
    for item in raw:
        n = norm(item)
        if n and n != full and n not in seen and len(n) >= 2:
            seen.add(n)
            out.append(n)
    return out


# ── 数据源 ───────────────────────────────────────────────────


def read_gpkg(path: Path) -> list[dict]:
    rows: list[dict] = []
    conn = sqlite3.connect(str(path))
    try:
        # 点
        for name, blob, other, place, man_made, address in conn.execute(
            'SELECT name, geom, other_tags, place, man_made, address FROM points '
            'WHERE name IS NOT NULL AND name <> ""'
        ):
            tags = parse_hstore(other)
            if place or man_made:
                tags.setdefault("place", place or "")
                tags.setdefault("man_made", man_made or "")
            cat = pick_category(tags)
            if not cat or not is_cjk_name(name):
                continue
            xy = geom_representative(blob)
            if not xy:
                continue
            rows.append({"name": name.strip(), "lon": xy[0], "lat": xy[1],
                         "category": cat, "tags": tags, "source": "osm:point"})
        # 面（地标几乎都是面：布达拉宫 / 大昭寺 / 罗布林卡）
        for name, blob, other, *cols in conn.execute(
            'SELECT name, geom, other_tags, tourism, historic, amenity, leisure, '
            'building, shop, office, aeroway, boundary, admin_level, '
            'landuse, natural, military, place, man_made FROM multipolygons '
            'WHERE name IS NOT NULL AND name <> ""'
        ):
            tags = parse_hstore(other)
            for k, v in zip(
                ("tourism", "historic", "amenity", "leisure", "building", "shop",
                 "office", "aeroway", "boundary", "admin_level",
                 "landuse", "natural", "military", "place", "man_made"), cols,
            ):
                if v:
                    tags.setdefault(k, str(v))
            if any(tags.get(k) for k in SKIP_POLY_KEYS):
                continue  # 行政区/土地利用/自然面不是 POI
            cat = pick_category(tags)
            if not cat or not is_cjk_name(name):
                continue
            xy = geom_representative(blob)
            if not xy or not (89.7 < xy[0] < 93.0 and 29.0 < xy[1] < 31.2):
                continue
            rows.append({"name": name.strip(), "lon": xy[0], "lat": xy[1],
                         "category": cat, "tags": tags, "source": "osm:area"})
    finally:
        conn.close()
    return rows


def read_csv(path: Path) -> list[dict]:
    rows: list[dict] = []
    with path.open(encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            name = (r.get("name") or "").strip()
            if not is_cjk_name(name):
                continue
            try:
                lon, lat = float(r["lng"]), float(r["lat"])
            except (KeyError, TypeError, ValueError):
                continue
            if not (89.7 < lon < 93.0 and 29.0 < lat < 31.2):
                continue
            rows.append({
                "name": name, "lon": lon, "lat": lat,
                "category": CSV_CATEGORY.get(r.get("cat") or "", r.get("cat") or None),
                "tags": {}, "source": "baidu",
                "uid": (r.get("uid") or "")[:16],
            })
    return rows


def dedupe(rows: list[dict]) -> list[dict]:
    """同名同址只留一条；同名异址（连锁店/多院）全留，靠距离兜底"""
    out: dict[tuple[str, int, int], dict] = {}
    for r in rows:
        key = (norm(r["name"]), round(r["lon"] * 1e4), round(r["lat"] * 1e4))
        if key not in out:
            out[key] = r
    return list(out.values())


def to_records(rows: list[dict]) -> list[tuple]:
    recs = []
    for i, r in enumerate(rows):
        nm = r["name"]
        n = norm(nm)
        if not n or len(n) < 2:
            continue
        uid = r.get("uid") or f"{i:05d}"
        rid = f"poi-{r['source'].replace(':', '-')}-{uid}"
        recs.append((
            rid, nm, n, collect_aliases(nm, r["tags"]), r["category"],
            r["lon"], r["lat"], r["source"],
        ))
    return recs


def distance_m(lon1, lat1, lon2, lat2) -> float:
    dx = (lon2 - lon1) * 111_320 * math.cos(math.radians((lat1 + lat2) / 2))
    dy = (lat2 - lat1) * 110_540
    return math.hypot(dx, dy)


# ── 主流程 ───────────────────────────────────────────────────


async def main(args: argparse.Namespace) -> int:
    gpkg, csv_path = Path(args.gpkg), Path(args.csv)
    if not gpkg.exists():
        print(f"[ERR] 找不到 GeoPackage: {gpkg}")
        return 2

    log(f"读 OSM {gpkg.name}")
    rows = read_gpkg(gpkg)
    log(f"  OSM 候选 {len(rows)} 条")
    if csv_path.exists():
        add = read_csv(csv_path)
        log(f"  百度候选 {len(add)} 条")
        rows.extend(add)
    else:
        log(f"  [WARN] 跳过百度 POI（缺 {csv_path}）")

    rows = dedupe(rows)
    recs = to_records(rows)
    log(f"去重后 {len(recs)} 条")

    # 覆盖度抽查：这几个是自然语言最可能提到的地标
    for probe in ("布达拉宫", "大昭寺", "罗布林卡", "色拉寺", "哲蚌寺", "八廓街"):
        p = norm(probe)
        exact = [r for r in recs if r[2] == p]
        fuzzy = [r for r in recs if p in r[2] or p in r[3]]
        hit = exact or fuzzy
        mark = "✓" if exact else ("~" if fuzzy else "✗")
        if hit:
            log(f"  {mark} {probe} → {hit[0][1]} ({hit[0][6]:.5f},{hit[0][5]:.5f})")
        else:
            log(f"  {mark} {probe} 未收录")

    if args.dry_run:
        from collections import Counter
        log("类别分布: " + str(Counter(r[4] for r in recs).most_common(12)))
        return 0

    conn = await asyncpg.connect(get_settings().database_url.replace(
        "postgresql+asyncpg://", "postgresql://"))
    try:
        async with conn.transaction():
            await conn.execute("DELETE FROM pois")
            await conn.executemany(
                """
                INSERT INTO pois (id, name, name_norm, aliases, category, lon, lat, geom, source)
                VALUES ($1, $2, $3, $4, $5, $6, $7,
                        ST_SetSRID(ST_MakePoint($6, $7, 0), 4326), $8)
                """,
                recs,
            )
        total = await conn.fetchval("SELECT count(*) FROM pois")
        cats = await conn.fetch(
            "SELECT category, count(*) n FROM pois GROUP BY category ORDER BY n DESC LIMIT 8")
        log(f"入库完成：pois = {total} 行")
        log("类别: " + ", ".join(f"{c['category']}={c['n']}" for c in cats))
    finally:
        await conn.close()
    return 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="拉萨 POI 地名库灌库")
    ap.add_argument("--gpkg", default=str(DEFAULT_GPKG))
    ap.add_argument("--csv", default=str(DEFAULT_CSV))
    ap.add_argument("--dry-run", action="store_true")
    sys.exit(asyncio.run(main(ap.parse_args())))
