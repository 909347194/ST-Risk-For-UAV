"""全流程：自然语言 → 任务分配 → 航线规划（拉萨城关区真实世界）。

一条命令跑完，每一步都有落盘产物::

    [NL]      POST {NODE_BASE}/api/v1/nl/parse        自然语言 → 任务数 / 场景 / 时间预算
    [地名]    pois 表匹配（norm 口径与 Node 的 poi.repo 一致）→ 经纬度
    [任务包]  data/missions/<mission_id>/              mission.json + nests/uavs/tasks.json
              scene_io.load_mission() 校验（frame_hash / z_abs / 巢容量）
    [分配]    POST {PY_BASE}/api/v1/tasks/allocate    本项目自研算法（cw / de / hungarian）
    [规划]    path_planning1 + data/worlds/<world_id>  真实建筑 + ASTER DEM，逐段出航迹
    [结果]    data/results/<mission_id>/run.json

坐标有三套，脚本里显式区分（这是最容易踩的坑）::

    WGS84 经纬度        任务包只存这个（scene_io 规定）
    world ENU           scene_io/pp1 的局地系，原点 = region bbox 左下角（91.04/29.605）
    系统 ENU            Node/空域模型/机队库用的系，原点 91.13/29.65 + UTM 46N 平移

机队坐标在库里是**系统 ENU**，任务点来自经纬度；两边都先归到 world ENU 再进算法，
否则两条尺子差 20~30 m（UTM 与等距圆柱 + 原点不同）。

用法::

    python scripts/run_lhasa_pipeline.py                 # 默认指令
    python scripts/run_lhasa_pipeline.py --instruction "派两架去布达拉宫和大昭寺巡检" --algorithm de
    python scripts/run_lhasa_pipeline.py --no-nl         # 不起 Node，只用地名匹配

前置：Python 服务与（可选）Node 服务已启动；根 `.env` 里 `UAV_DATABASE_URL` 可用。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import sys
import time
import unicodedata
import urllib.error
import urllib.request
from datetime import datetime
from itertools import pairwise
from pathlib import Path

import path_planning1 as pp1
import scene_io
import task_allocation1.terrain as ta_terrain
from shapely.geometry import Point, shape
from shapely.ops import transform as shapely_transform
from shapely.strtree import STRtree

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:          # 脚本直跑时 src 包不在路径上
    sys.path.insert(0, str(BACKEND))
DATA = BACKEND / "data"
WORLD_ID = "lhasa_chengguan"
DEFAULT_INSTRUCTION = "派三架无人机去布达拉宫、大昭寺、罗布林卡、色拉寺巡检，最后回最近的机巢，2秒内出结果"

NODE_BASE = os.getenv("NODE_BASE", "http://127.0.0.1:3000")
PY_BASE = os.getenv("PY_BASE", "http://127.0.0.1:8000")

#: 系统 ENU 原点（与 scripts/seed_uavs_lhasa.py、空域模型同一口径）
ORIGIN_LON, ORIGIN_LAT = 91.13, 29.65

#: 任务点/机巢离建筑的最小净空（pp1 默认 5 m + 2 m 栅格容差，留余量）
SNAP_CLEARANCE_M = 12.0


# ── 小工具 ────────────────────────────────────────────────

def norm(name: str) -> str:
    """与 Node `poi.repo.ts:normPlace()` / `scripts/seed_pois_lhasa.py` 同一套归一化"""
    text = unicodedata.normalize("NFKC", name or "").lower()
    return "".join(ch for ch in text if ch.isdigit() or ("a" <= ch <= "z") or "\u4e00" <= ch <= "\u9fff" or ch == " ")


def core(name: str) -> str:
    """括号前的主体名（「布达拉宫（红山）」→「布达拉宫」）"""
    text = (name or "").split("（")[0].split("(")[0]
    return norm(text).strip()


def call_json(base: str, path: str, body: dict | None = None, timeout: float = 60.0):
    data = None if body is None else json.dumps(body).encode("utf-8")
    req = urllib.request.Request(base + path, data=data,
                                 method="POST" if body is not None else "GET",
                                 headers={"Content-Type": "application/json"})
    t0 = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read() or b"null"), time.perf_counter() - t0
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read() or b"null"), time.perf_counter() - t0


def database_url() -> str:
    """从根 .env 取 DSN（与后端服务同一份配置）"""
    for line in (BACKEND.parents[2] / ".env").read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line.startswith("UAV_DATABASE_URL="):
            return line.split("=", 1)[1].replace("+asyncpg", "")
    raise SystemExit("根 .env 里没有 UAV_DATABASE_URL")


async def query_pois() -> list[dict]:
    import asyncpg

    conn = await asyncpg.connect(database_url(), timeout=6)
    try:
        rows = await conn.fetch("select name, category, lon, lat from pois")
        return [dict(r) for r in rows]
    finally:
        await conn.close()


async def query_uavs() -> list[dict]:
    """库里的机队：位置是系统 ENU 米，这里顺手反算回经纬度"""
    import asyncpg

    conn = await asyncpg.connect(database_url(), timeout=6)
    try:
        origin = await conn.fetchrow(
            "select ST_X(ST_Transform(ST_SetSRID(ST_MakePoint($1,$2),4326),32646)) ox,"
            "       ST_Y(ST_Transform(ST_SetSRID(ST_MakePoint($1,$2),4326),32646)) oy",
            ORIGIN_LON, ORIGIN_LAT)
        rows = await conn.fetch(
            "select id, ST_X(position) x, ST_Y(position) y, speed, max_payload, battery"
            "  from uavs where status = 'idle' and id like 'uav-lh-%' order by id")
        out = []
        for r in rows:
            lonlat = await conn.fetchrow(
                "select ST_X(ST_Transform(ST_SetSRID(ST_MakePoint($1,$2),32646),4326)) lon,"
                "       ST_Y(ST_Transform(ST_SetSRID(ST_MakePoint($1,$2),32646),4326)) lat",
                origin["ox"] + r["x"], origin["oy"] + r["y"])
            out.append({
                "id": r["id"], "enu": (r["x"], r["y"]),
                "lon": lonlat["lon"], "lat": lonlat["lat"],
                "speed": r["speed"], "max_payload": r["max_payload"], "battery": r["battery"],
            })
        return out
    finally:
        await conn.close()


# ── ① 自然语言 ────────────────────────────────────────────

def nl_parse(instruction: str) -> tuple[int | None, dict | None]:
    """返回 (HTTP 状态, 响应体)

    422 不是异常：Node 会把**未命中的地名**放在 `unrecognized` 里返回，
    这正是地理编码兜底要的输入（见 `geocode_places`）。
    """
    status, body, dt = call_json(NODE_BASE, "/api/v1/nl/parse", {"instruction": instruction}, 90)
    if status != 200:
        print(f"  NL 返回 {status}：{str(body)[:160]}")
        return status, body if isinstance(body, dict) else None
    req = body.get("request") or {}
    print(f"  LLM={body.get('model')} 任务数={len(req.get('tasks') or [])} "
          f"场景={ {k: v for k, v in (req.get('scenario') or {}).items() if v is not None} } {dt:.1f}s")
    return status, body


def match_places(instruction: str, pois: list[dict], limit: int) -> list[dict]:
    """从指令里按「最长地名」匹配 POI（同址多个候选取名字最短的那个，通常是地标本体）"""
    text = norm(instruction)
    candidates: list[tuple[str, dict]] = []
    for p in pois:
        c = core(p["name"])
        if len(c) >= 2 and c in text:
            candidates.append((c, p))
    candidates.sort(key=lambda kv: (-len(kv[0]), len(kv[1]["name"])))

    taken: list[tuple[int, int]] = []
    picked: list[dict] = []
    seen: set[str] = set()
    for c, p in candidates:
        start = text.find(c)
        if start < 0:
            continue
        end = start + len(c)
        if any(not (end <= s or start >= e) for s, e in taken):
            continue                                  # 与已选地名重叠
        if c in seen:
            continue
        taken.append((start, end))
        seen.add(c)
        picked.append({"name": c if c == core(p["name"]) else p["name"],
                       "lon": p["lon"], "lat": p["lat"], "span": start})
        if len(picked) >= limit:
            break
    picked.sort(key=lambda d: d["span"])
    return picked


# ── ①b pois 未命中 → 百度地理编码兜底 ─────────────────────

def make_geocoder(region: str = "拉萨市"):
    """没配 BAIDU_MAP_AK / BAIDU_MAP_AUTH_TOKEN 时返回 None

    None 与"查无此地"要分开：前者是没开能力，后者是地名不在百度库里。
    """
    from src.services.geocoding import BaiduGeocoder

    gc = BaiduGeocoder.from_env(region=region)
    return gc if gc.enabled else None


def geocode_places(names: list[str], geocoder,
                   bounds: tuple[float, float, float, float] | None = None
                   ) -> tuple[list[dict], list[dict]]:
    """地名 → 百度地理编码 → WGS84 坐标（带伪命中过滤）

    只有 pois 表没命中时才走到这里。返回 (places, misses)，每条命中都打印
    confidence/level —— 「布达拉宫」和「垂琼村」都可能返回 status=0，
    区别只在 confidence：前者 50，后者 20（误差 177 km）。

    `bounds` 是运营区 (lon_min, lat_min, lon_max, lat_max)：地理编码对全国地址都
    有结果，但运营区外的点写进任务包只会在规划时炸 `out_of_flight_band`，
    不如在这里就判掉。
    """
    from src.services.geocoding import GeocodeHit

    hits = asyncio.run(geocoder.geocode_many(names))
    places: list[dict] = []
    misses: list[dict] = []
    for i, n in enumerate(names):
        r = hits.get(n)
        if not isinstance(r, GeocodeHit):
            reason = getattr(r, "reason", "unknown")
            detail = getattr(r, "detail", "")
            misses.append({"name": n, "reason": reason, "detail": detail})
            print(f"  {n:<12} ✗ {reason} {detail}")
            continue
        if bounds and not (bounds[0] <= r.lon <= bounds[2] and bounds[1] <= r.lat <= bounds[3]):
            misses.append({"name": n, "reason": "out_of_world",
                           "detail": f"({r.lon:.5f}, {r.lat:.5f}) 不在运营区"})
            print(f"  {n:<12} ✗ out_of_world ({r.lon:.5f}, {r.lat:.5f})")
            continue
        places.append({"name": n, "lon": r.lon, "lat": r.lat, "span": i,
                       "source": r.source, "confidence": r.confidence})
        print(f"  {n:<12} ({r.lon:.5f}, {r.lat:.5f})  {r.source} "
              f"conf={r.confidence} level={r.level or '-'} ±{r.accuracy_m:.0f}m")
    return places, misses


# ── ② 几何：吸附到建筑外 ──────────────────────────────────

def world_bounds(world: scene_io.World) -> tuple[float, float, float, float]:
    """运营区经纬度包络 (lon_min, lat_min, lon_max, lat_max)"""
    data = json.loads(world.region_path.read_text(encoding="utf-8"))
    return shape(data["features"][0]["geometry"]).bounds


def load_buildings(world_root: Path, world: scene_io.World) -> tuple[list, STRtree]:
    """读建筑轮廓，投到 world ENU 米（净空按米算，不能用经纬度当米用）"""
    data = json.loads((world_root / "building" / "buildings.geojson").read_text(encoding="utf-8"))
    lon0, lat0 = world.frame.lon0, world.frame.lat0
    m_lon = world.frame.m_per_deg_lon
    m_lat = 110574.0

    def to_enu(x, y, z=None):
        return (x - lon0) * m_lon, (y - lat0) * m_lat

    geoms = [shapely_transform(to_enu, shape(f["geometry"])) for f in data["features"]]
    return geoms, STRtree(geoms)


def clearance(x: float, y: float, tree: STRtree, probe: float = 300.0) -> float:
    """点到最近建筑轮廓的距离（点在楼内 = 0）

    注意不能直接 ``tree.query(Point)``：STRtree 只按 bbox 相交筛，点本身 bbox 退化，
    离楼 1 m 也会漏判成"无限远"。用一个小圆做探测窗再算真距离。
    """
    pt = Point(x, y)
    idx = tree.query(pt.buffer(probe))
    if len(idx) == 0:
        return probe
    return min(pt.distance(tree.geometries[i]) for i in idx)


def snap_to_free(x: float, y: float, tree: STRtree,
                 need: float = SNAP_CLEARANCE_M, max_r: float = 300.0) -> tuple[float, float, float]:
    """POI 质心常落在建筑轮廓里 → 螺旋外扩到最近空地（与 seed_uavs_lhasa.py 同样的做法）"""
    if clearance(x, y, tree) >= need:
        return x, y, 0.0
    r = 10.0
    while r <= max_r:
        for k in range(12):
            ang = 2 * math.pi * k / 12
            cx, cy = x + r * math.cos(ang), y + r * math.sin(ang)
            if clearance(cx, cy, tree) >= need:
                return cx, cy, r
        r += 10.0
    return x, y, -1.0


# ── ③ 任务包 ──────────────────────────────────────────────

def write_mission(mission_id: str, world: scene_io.World, terrain,
                  uavs: list[dict], places: list[dict], agl: float,
                  tree: STRtree, scenario: dict | None, instruction: str) -> scene_io.Mission:
    root = DATA / "missions" / mission_id
    root.mkdir(parents=True, exist_ok=True)

    def world_enu(lon: float, lat: float) -> tuple[float, float]:
        return world.frame.to_local(lon, lat)

    def ground_z(x: float, y: float) -> float:
        return float(terrain.ground_z([x], [y])[0])

    uav_rows, nest_rows, task_rows = [], [], []
    for i, u in enumerate(uavs, start=1):
        wx, wy = world_enu(u["lon"], u["lat"])
        sx, sy, off = snap_to_free(wx, wy, tree)
        lon2, lat2 = world.frame.to_lonlat(sx, sy)
        uav_rows.append({
            "id": i, "nest_id": i, "name": u["id"],
            "lon": round(lon2, 7), "lat": round(lat2, 7),
            "z_abs": round(ground_z(sx, sy), 1),
            "speed": u["speed"], "max_payload": u["max_payload"], "battery": u["battery"],
            "status": "IDLE", "snap_m": round(off, 1),
        })
        nest_rows.append({
            "id": i, "name": f"{u['id']} 停放点",
            "lon": round(lon2, 7), "lat": round(lat2, 7),
            "z_abs": round(ground_z(sx, sy), 1),
            "capacity": 4,
        })

    for i, p in enumerate(places, start=1):
        wx, wy = world_enu(p["lon"], p["lat"])
        sx, sy, off = snap_to_free(wx, wy, tree)
        lon2, lat2 = world.frame.to_lonlat(sx, sy)
        task_rows.append({
            "id": i, "name": p["name"],
            "lon": round(lon2, 7), "lat": round(lat2, 7),
            "z_abs": round(ground_z(sx, sy) + agl, 1),   # 任务高度 = 地面 + 巡航真高
            "reward": 1.0, "snap_m": round(off, 1),
        })

    mission = {
        "schema": 1,
        "mission_id": mission_id,
        "world_id": world.world_id,
        "frame_hash": world.frame_hash,
        "current_time": 0.0,
        "time_base": "relative_s",
        "z_basis": "absolute_enu_z",
        "instruction": instruction,
        "scenario": scenario or {},
        "solver": {"algorithm": "cw"},
        "problem": {"default_service_time": 120.0},
        "cost": {"model": "vertical_section", "cruise_agl_m": agl},
    }
    (root / "mission.json").write_text(json.dumps(mission, ensure_ascii=False, indent=2), encoding="utf-8")
    for name, rows in (("nests.json", nest_rows), ("uavs.json", uav_rows), ("tasks.json", task_rows)):
        (root / name).write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")

    loaded = scene_io.load_mission(root, world=world)     # 一次报全数据问题
    print(f"  任务包 {root.relative_to(DATA.parent)}：{len(nest_rows)} 巢 / {len(uav_rows)} 机 / "
          f"{len(task_rows)} 任务；load_mission 通过（frame_hash={loaded.world.frame_hash}）")
    return loaded


# ── ④ 分配 ────────────────────────────────────────────────

def allocate(mission: scene_io.Mission, algorithm: str, db_uavs: list[dict]) -> dict:
    """调本项目自研分配算法（mission.uavs 的 id 是 1..N，与 db_uavs 顺序一一对应）"""
    uavs = [{
        "id": f"u{u.id}", "position": {"x": u.x, "y": u.y, "z": u.z},
        "speed": u.speed,
        "max_payload": db_uavs[u.id - 1]["max_payload"],   # mission 包只存场景字段，载荷/电量回库取
        "battery": db_uavs[u.id - 1]["battery"], "status": "idle",
    } for u in mission.uavs]
    tasks = [{
        "id": f"t{t.id}", "position": {"x": t.x, "y": t.y, "z": t.z},
        "priority": "medium", "payload_weight": 0.0, "time_limit": None,
    } for t in mission.tasks]

    status, body, dt = call_json(PY_BASE, "/api/v1/tasks/allocate",
                                 {"uavs": uavs, "tasks": tasks, "algorithm": algorithm, "params": {}},
                                 timeout=120)
    if status != 200:
        raise SystemExit(f"分配失败 {status}: {str(body)[:300]}")
    print(f"  {body['algorithm_used']}：{len(body['allocations'])} 条分配，"
          f"未分配 {len(body['unassigned_tasks'])} 个 {dt:.2f}s")
    return body


# ── ⑤ 规划 ────────────────────────────────────────────────

def order_tasks(nest: scene_io.SceneNest, tasks: list[scene_io.SceneTask]) -> list[scene_io.SceneTask]:
    """分配只给「谁做哪些」，航段顺序用最近邻排（每一步从当前点取最近的未访问任务）"""
    remaining, order = list(tasks), []
    cur = (nest.x, nest.y)
    while remaining:
        nxt = min(remaining, key=lambda t: math.hypot(t.x - cur[0], t.y - cur[1]))
        order.append(nxt)
        remaining.remove(nxt)
        cur = (nxt.x, nxt.y)
    return order


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--instruction", default=DEFAULT_INSTRUCTION)
    ap.add_argument("--algorithm", default="cw", choices=["cw", "de", "hungarian", "auction"])
    ap.add_argument("--agl", type=float, default=30.0, help="巡航真高（米），任务点 z_abs = 地面 + AGL")
    ap.add_argument("--mission-id", default="lhasa_chengguan_demo")
    ap.add_argument("--max-uavs", type=int, default=5)
    ap.add_argument("--no-nl", action="store_true", help="跳过 Node 自然语言解析")
    ap.add_argument("--no-geocode", action="store_true",
                    help="pois 未命中时不调百度地理编码（默认调，需 BAIDU_MAP_AK 或 BAIDU_MAP_AUTH_TOKEN）")
    args = ap.parse_args()

    t_all = time.perf_counter()
    world = scene_io.load_world(DATA / "worlds" / WORLD_ID)
    terrain = ta_terrain.load_world_terrain(str(DATA / "worlds" / WORLD_ID))
    buildings, tree = load_buildings(DATA / "worlds" / WORLD_ID, world)
    print(f"世界 {world.world_id}：{len(buildings)} 栋建筑，frame={world.frame}")

    print("\n① 自然语言")
    nl_status, parsed = (None, None) if args.no_nl else nl_parse(args.instruction)
    scenario = (parsed or {}).get("request", {}).get("scenario") or {}
    n_tasks = len(((parsed or {}).get("request") or {}).get("tasks") or []) or 4

    print("② 地名 → 坐标（pois 表）")
    places = match_places(args.instruction, asyncio.run(query_pois()), n_tasks)

    # NL 返回 422 时会带回「未识别的地名」——这正是地理编码兜底的输入。
    # pois 覆盖不到的新地名/小店名走这条路，坐标纠偏成 WGS84 后与 pois 同口径。
    missing = [str(s).strip() for s in ((parsed or {}).get("unrecognized") or [])] if nl_status == 422 else []
    if missing and not args.no_geocode:
        geocoder = make_geocoder()
        if geocoder is None:
            print("  ⚠ 地名未命中 pois，且未配置地理编码"
                  "（BAIDU_MAP_AK / BAIDU_MAP_AUTH_TOKEN），跳过兜底")
        else:
            print(f"  pois 未命中 {len(missing)} 个地名，走百度地理编码（{geocoder.channel}）：")
            geo_places, misses = geocode_places(missing, geocoder, world_bounds(world))
            have = {p["name"] for p in places}
            places += [dict(g, span=1000 + g["span"]) for g in geo_places if g["name"] not in have]
            if misses:
                print("  ✗ 仍无法解析：" + "、".join(m["name"] for m in misses))

    if not places:
        raise SystemExit("指令里没有匹配到地名（pois 与地理编码均未命中），换个说法")
    for p in places:
        tag = f"  [{p['source']} conf={p['confidence']}]" if p.get("source") else ""
        print(f"  {p['name']:<12} ({p['lon']:.5f}, {p['lat']:.5f}){tag}")

    print("③ 机队（库里的 idle 拉萨机）")
    uavs = asyncio.run(query_uavs())[: args.max_uavs]
    if not uavs:
        raise SystemExit("库里没有 idle 的 uav-lh-* 机（先跑 scripts/seed_uavs_lhasa.py）")
    print(f"  {len(uavs)} 架：" + "、".join(u["id"] for u in uavs))

    print("④ 任务包")
    mission = write_mission(args.mission_id, world, terrain, uavs, places, args.agl,
                            tree, scenario, args.instruction)
    by_uav = {u.id: u for u in mission.uavs}
    by_task = {t.id: t for t in mission.tasks}
    by_nest = {n.id: n for n in mission.nests}

    print("⑤ 任务分配")
    alloc = allocate(mission, args.algorithm, uavs)
    grouped: dict[int, list[int]] = {}
    for a in alloc["allocations"]:
        grouped.setdefault(int(a["uav_id"][1:]), []).append(int(a["task_id"][1:]))

    print("⑥ 航线规划（path_planning1 + 真实建筑/DEM）")
    ctx = pp1.create_context({"world": world.world_kwargs(field_mode="on_demand",
                                                          max_od_length_m=20000),
                              "params": {}})
    task_names = {i: p["name"] for i, p in enumerate(places, start=1)}

    def label(p) -> str:
        if isinstance(p, scene_io.SceneNest):
            return f"巢{p.id}"
        return task_names.get(p.id, f"task-{p.id}")

    def plan_z(p) -> float:
        """巢在地面（z=地面），规划要按起飞真高算：地面 + AGL"""
        return p.z if isinstance(p, scene_io.SceneTask) else p.z + args.agl

    legs, total_len, total_dur = [], 0.0, 0.0
    for uid, tids in sorted(grouped.items()):
        uav, nest = by_uav[uid], by_nest[by_uav[uid].nest_id]
        route = [nest] + order_tasks(nest, [by_task[t] for t in tids]) + [nest]
        print(f"  {uav.id} 路线：" + " → ".join(label(p) for p in route))

        for a, b in pairwise(route):
            s, e = (a.x, a.y), (b.x, b.y)
            t0 = time.perf_counter()
            res = ctx.plan(s, e, plan_z(a), goal_z_m=plan_z(b))
            dt = time.perf_counter() - t0
            if not res.ok:
                legs.append({"uav": uav.id, "from": label(a), "to": label(b),
                             "ok": False, "failure_code": res.failure_code.value,
                             "message": res.message, "seconds": round(dt, 2)})
                print(f"    ✗ {legs[-1]['from']} → {legs[-1]['to']}: {res.failure_code.value} "
                      f"({res.message[:60] if res.message else ''})")
                continue

            m = res.metrics_dict() or {}
            length = float(m.get("length_m") or 0.0)
            dur = float(m.get("duration_s") or 0.0)
            total_len += length
            total_dur += dur
            traj = res.trajectory.position_enu if res.trajectory is not None else res.path_enu
            poly: list[list[float]] = []
            if traj is not None and len(traj):
                step = max(1, len(traj) // 25)
                poly = [[round(float(p[0]), 1), round(float(p[1]), 1), round(float(p[2]), 1)]
                        for p in traj[::step]]
                if poly[-1] != [round(float(traj[-1][0]), 1), round(float(traj[-1][1]), 1),
                                round(float(traj[-1][2]), 1)]:
                    poly.append([round(float(traj[-1][0]), 1), round(float(traj[-1][1]), 1),
                                 round(float(traj[-1][2]), 1)])
            legs.append({
                "uav": uav.id,
                "from": label(a),
                "to": label(b),
                "ok": True, "degraded": res.trajectory is None,
                "length_m": round(length, 1), "duration_s": round(dur, 1),
                "min_clearance_m": round(float(m.get("min_clearance_m") or 0.0), 2),
                "agl_min_m": round(float(m.get("agl_min_m") or 0.0), 1),
                "agl_max_m": round(float(m.get("agl_max_m") or 0.0), 1),
                "z_min_m": round(min((p[2] for p in poly), default=0.0), 1),
                "z_max_m": round(max((p[2] for p in poly), default=0.0), 1),
                "polyline": poly,          # world ENU 米，抽稀到 ~25 点（画图/复核用）
                "points": len(traj) if traj is not None else 0,
                "seconds": round(dt, 2),
            })
            print(f"    ✓ {legs[-1]['from']} → {legs[-1]['to']}: {length:.0f} m / {dur:.1f} s "
                  f"净空 {legs[-1]['min_clearance_m']} m，{dt:.1f} s 求解"
                  + ("（降级）" if legs[-1]["degraded"] else ""))

    ok = [l for l in legs if l["ok"]]
    print(f"\n汇总：{len(ok)}/{len(legs)} 段成功，总航程 {total_len / 1000:.2f} km，"
          f"总时长 {total_dur / 60:.1f} min，全流程 {time.perf_counter() - t_all:.1f} s")

    out_dir = DATA / "results" / args.mission_id
    out_dir.mkdir(parents=True, exist_ok=True)
    report = {
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "world_id": world.world_id,
        "world_digest": world.dataset_digest,
        "frame_hash": world.frame_hash,
        "instruction": args.instruction,
        "nl": {"model": (parsed or {}).get("model"), "scenario": scenario,
               "tasks_recognized": n_tasks},
        "places": [{k: v for k, v in p.items() if k != "span"} for p in places],
        "mission": {"id": mission.mission_id, "n_uavs": len(mission.uavs),
                    "n_tasks": len(mission.tasks), "n_nests": len(mission.nests)},
        "allocation": {"algorithm": alloc["algorithm_used"],
                       "allocations": alloc["allocations"],
                       "unassigned": alloc["unassigned_tasks"]},
        "plans": legs,
        "totals": {"ok_legs": len(ok), "legs": len(legs),
                   "length_km": round(total_len / 1000, 2),
                   "duration_min": round(total_dur / 60, 2)},
    }
    (out_dir / "run.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"结果：{(out_dir / 'run.json').relative_to(BACKEND)}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
