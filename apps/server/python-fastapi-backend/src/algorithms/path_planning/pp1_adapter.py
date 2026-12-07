"""用 uav-path-planning1（``path_planning1``）执行航线规划。

库的世界是一份城市数据集（``region.geojson`` + ``building/*.geojson`` + 可选 ``dem.tif``），
而本服务的入参是"起终点 + 一组圆形障碍 + 可选 bounds"。适配层负责两者之间的翻译：

① **区域**：``bounds`` 优先，否则取起终点与障碍的包络外扩 50 m，写成临时 ``region.geojson``；
② **障碍**：每个圆写成外接 12 边形建筑，``Height`` 取圆的顶高（``Obstacle.center.z``，
   即建筑高度）：库按 3D 棱柱判定，航线可以从**低于飞行高度的楼顶上方**通过。
   没带顶高的圆（``z<=0``）写 500 m（远高于 120 m 的飞行带上限）⇒ 退化成
   "圆形障碍是 2D 阻挡、只能绕飞"的旧语义；
③ **求解**：``create_context(field_mode=on_demand)`` + ``ctx.plan(...)``。

按库文档（v0.4.0）对齐的四条口径：

* **坐标原点**：库的 ENU 原点是 region bbox 左下角，不是 (0, 0)。故
  ``库坐标 = 请求坐标 - (x_min, y_min)``，结果再加回来。
* **高度只有绝对 z**：请求 ``z > 0`` 原样当绝对高程传，落在飞行带外由库报
  ``out_of_flight_band``（不静默抬高）；``z <= 0`` 视为"未指定"，用 30 m 真高
  （``with_dem=False`` ⇒ 地面 0 ⇒ 绝对 z = 真高）。
* **终点另有判定**（见 ``_goal_z``）：终点落在建筑内 ⇒ 楼顶 + 10 m（显式更高的
  高度保留）；落在空地 ⇒ 未给高度时 10 m（飞行带下限），给了就按给的飞。
* **``ctx`` 一次、``plan`` 每段一次**：``ctx`` 按"区域 + 障碍 + 参数"缓存复用
  （``_CTX_CACHE_SIZE`` 条，LRU）；参数在建 ``ctx`` 时固定，请求期不能换。
* **`trajectory is None` 是降级不是失败**：标 ``degraded``，``duration_s`` 不可信。

为什么用 ``on_demand`` 而不是文档推荐的生产模式 ``startup`` + ``field_artifact``：
本服务的"世界"由每条请求的障碍集合临时合成，没有稳定的城市数据集可预建全域场，
``startup`` 的 120 s 建场无法摊到请求上。单段实测 0.5–3.5 s，Node 侧 10 s 超时够用。
"""

from __future__ import annotations

import hashlib
import json
import math
import shutil
import tempfile
import threading
from collections import OrderedDict
from pathlib import Path

import path_planning1 as pp1

from src.algorithms.path_planning._common import GOAL_ROOF_CLEARANCE_M, validate_bounds
from src.domain.exceptions import PathPlanningInfeasible
from src.domain.models import Obstacle, Position, Waypoint
from src.utils.config import get_settings

#: 圆形障碍写成建筑时的多边形边数（12 边形与圆的面积误差 < 2.5%）
_POLY_SIDES = 12
#: 障碍**没有**顶高信息时的保底高度：高于库的 120 m 飞行带上限 ⇒ 只能绕飞、不能越过
#: （有顶高时按真实值写，库按 3D 棱柱判定，航线可从楼顶上方通过）
_OBSTACLE_HEIGHT_M = 500.0
#: 无障碍时也要有建筑（库拒绝"一栋楼都没有"的世界），放一个区域外的 2 m 小块
_DUMMY_BUILDING_SIZE_M = 2.0
#: 请求坐标 → 经纬度的固定锚点（库只吃 WGS84）。本服务全部是局地米制，锚点只要固定即可
_ANCHOR_LON = 116.39
_ANCHOR_LAT = 39.90
#: 返回航点上限（轨迹点可能上百个，接口层不需要这么密）
_MAX_WAYPOINTS = 120
#: 请求 z <= 0（未指定高度）时用的巡航真高，会被夹进飞行带
_DEFAULT_AGL_M = 30.0
#: 终点在空地、且调用方没给高度时的默认真高（米）—— 与库的飞行带下限对齐
_DEFAULT_GOAL_AGL_M = 10.0
#: 飞行带边界容差（米）：只吸收轨迹取点/浮点误差，超过这个量仍按越界报错
_BAND_EPS = 0.05
#: 复用的 ctx 条数。ctx 里只有小窗口栅格，8 条足够覆盖并发请求
_CTX_CACHE_SIZE = 8
#: 合成世界目录的根（按缓存键分目录，跨请求复用）
_WORLD_ROOT = Path(tempfile.gettempdir()) / "st-risk-pp1-worlds"

_FRAME = pp1.LocalFrame(lon0=_ANCHOR_LON, lat0=_ANCHOR_LAT, lat_ref=_ANCHOR_LAT)

#: 旧实现的参数名 → 库的等价旋钮（Node 侧 planPath(params) 转发的是自由 dict）
_LEGACY_PARAMS: dict[str, tuple[str, str] | None] = {
    "grid_resolution": ("spacing_m", ""),      # 三轴同值
    "search_margin": ("roi", "margin_m"),
    "max_iterations": ("planner", "rrt_max_iters"),
    "step_size": ("planner", "rrt_step_m"),
    "goal_threshold": None,                    # 库无等价物，忽略
}

#: 端点类失败码：调用方改点就能解决 → 400
_ENDPOINT_CODES = frozenset({
    "outside_world", "od_too_long", "out_of_flight_band",
    "start_or_goal_blocked", "endpoint_in_nofly",
})
#: 走廊类失败码：几何上确实无解 → 422（业务不可行，不是请求格式错）
_NO_PATH_CODES = frozenset({"rrt_no_path", "roi_no_path"})


class WaypointList(list):
    """航点列表 + 求解元信息

    注册表的契约是 ``algo_fn(...) -> list[Waypoint]``，服务层还要拿到库给的
    ``length_m / duration_s / degraded``——用 list 子类挂 ``meta``，不改签名。
    """

    __slots__ = ("meta",)

    def __init__(self, waypoints: list[Waypoint], meta: dict) -> None:
        super().__init__(waypoints)
        self.meta = meta


# ── 参数：旧名翻译 + 原生参数透传 ──────────────────────────────

def _translate_params(params: dict | None, grid_resolution: float | None) -> dict:
    """请求 ``params`` → 库的 ``params`` 段

    库的原生参数（``roi`` / ``vehicle`` / ``planner`` / ``agl_*`` / ``seed`` /
    ``spacing_m``）原样透传，未知识别交给库自己报 ``ValueError``（文档：未知键不静默忽略）；
    旧实现的平铺参数（``grid_resolution`` 等）翻译成等价旋钮。
    """
    out: dict = {}
    src = dict(params or {})

    for legacy, target in _LEGACY_PARAMS.items():
        if legacy not in src:
            continue
        value = src.pop(legacy)
        if target is None:
            continue
        section, name = target
        if section == "spacing_m":
            out["spacing_m"] = [float(value)] * 3
        else:
            out.setdefault(section, {})[name] = value

    if grid_resolution and grid_resolution > 0:
        out.setdefault("spacing_m", [float(grid_resolution)] * 3)

    for key, value in src.items():
        if key == "bounds":                     # 已由端点消费
            continue
        if key == "spacing_m" and not isinstance(value, (list, tuple)):
            out["spacing_m"] = [float(value)] * 3
            continue
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = {**out[key], **value}
        else:
            out[key] = value
    return out


def _merge_params(auto: dict, user: dict) -> dict:
    """自动推导的走廊参数 + 用户参数（用户优先，按段深合并）"""
    merged = {k: (dict(v) if isinstance(v, dict) else v) for k, v in auto.items()}
    for key, value in user.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = {**merged[key], **value}
        else:
            merged[key] = value
    return merged


# ── 区域与几何 ────────────────────────────────────────────

def _region(start: Position, goal: Position, obstacles: list[Obstacle],
            bounds: dict | None) -> tuple[float, float, float, float]:
    """规划区域包络 (x_min, y_min, x_max, y_max)"""
    if bounds:
        validate_bounds(bounds)
        x0, x1 = float(bounds["x_min"]), float(bounds["x_max"])
        y0, y1 = float(bounds["y_min"]), float(bounds["y_max"])
        if x1 <= x0 or y1 <= y0:
            raise ValueError(f"bounds 的 x_max/y_max 必须大于 x_min/y_min，收到 {bounds}")
        return x0, y0, x1, y1

    margin = get_settings().default_search_margin
    xs = [start.x, goal.x] + [o.center.x - o.radius for o in obstacles] + \
         [o.center.x + o.radius for o in obstacles]
    ys = [start.y, goal.y] + [o.center.y - o.radius for o in obstacles] + \
         [o.center.y + o.radius for o in obstacles]
    return min(xs) - margin, min(ys) - margin, max(xs) + margin, max(ys) + margin


def _half_width(start: Position, goal: Position, obstacles: list[Obstacle],
                region: tuple[float, float, float, float]) -> float:
    """走廊半宽：足够的横向腾挪空间，能绕过离基线最远的那个障碍

    库的走廊是"基线 ± 半宽"，半宽不够时 RRT 折线会冲出走廊、NLP 直接无解
    （``roi_no_path``）。按"障碍横向偏移 + 半径 + 余量"算，再用区域半对角线封顶。
    """
    x0, y0, x1, y1 = region
    cap = 0.5 * math.hypot(x1 - x0, y1 - y0)
    length = math.hypot(goal.x - start.x, goal.y - start.y)
    if length < 1e-9:
        return max(30.0, min(cap, 200.0))

    ux, uy = (goal.x - start.x) / length, (goal.y - start.y) / length
    need = 0.0
    for obs in obstacles:
        dx, dy = obs.center.x - start.x, obs.center.y - start.y
        along = dx * ux + dy * uy
        if -50.0 <= along <= length + 50.0:      # 只算真正挡在途中的
            lateral = abs(dx * uy - dy * ux)
            need = max(need, lateral + obs.radius)
    return max(30.0, min(cap, need + 20.0))


#: 障碍数超过这个值就先求并集再落盘。空中模型（`model_id` 模式）一栋楼会被拆成
#: 8 个左右的圆，2.4 km 航线实测 7.7 万个 —— 逐个写成建筑会让库装载爆炸
_UNION_THRESHOLD = 64
#: 求并集时圆的折线段数（4 段/象限 ⇒ 16 边形，与单圆 12 边形同量级误差）
_UNION_QUAD_SEGS = 4


def _obstacle_height(obs: Obstacle) -> float:
    """障碍顶高：有真实高度用真实值（库按 3D 棱柱判定，可从楼顶上方通过）；
    没有高度信息则用保底值，退化成"只能绕飞、不能越过"的旧语义。"""
    top = float(obs.center.z or 0.0)
    return top if top > 0.0 else _OBSTACLE_HEIGHT_M


def _circle_rings(obstacles: list[Obstacle]) -> list[list[tuple[float, float]]]:
    """圆形障碍 → 多边形环（默认逐圆 12 边形）"""
    rings = []
    for obs in obstacles:
        cx, cy, r = obs.center.x, obs.center.y, obs.radius
        ring = [(cx + r * math.cos(2 * math.pi * k / _POLY_SIDES),
                 cy + r * math.sin(2 * math.pi * k / _POLY_SIDES))
                for k in range(_POLY_SIDES)]
        rings.append(ring + [ring[0]])
    return rings


def _obstacle_prisms(
    obstacles: list[Obstacle],
) -> list[tuple[list[tuple[float, float]], float]]:
    """圆形障碍 → ``[(多边形环, 顶高)]``；数量大时先求并集，把同楼/相邻的圆合成一块

    并集只取外环：圆围成一圈时中间的空洞会被填上——保守方向，宁可多绕。
    并集**按顶高分档**做：同一片里 30 m 的楼若和 100 m 的楼合成一个实体，
    矮楼就再也飞不过去了。同一栋楼的圆顶高相同，天然落在同一档里。
    """
    if len(obstacles) <= _UNION_THRESHOLD:
        return [(ring, _obstacle_height(o))
                for ring, o in zip(_circle_rings(obstacles), obstacles)]

    try:
        from shapely.geometry import Point
        from shapely.ops import unary_union

        groups: dict[float, list[Obstacle]] = {}
        for obs in obstacles:
            groups.setdefault(round(_obstacle_height(obs), 1), []).append(obs)

        prisms: list[tuple[list[tuple[float, float]], float]] = []
        for height, group in groups.items():
            merged = unary_union([
                Point(o.center.x, o.center.y).buffer(o.radius, quad_segs=_UNION_QUAD_SEGS)
                for o in group
            ])
            for part in getattr(merged, "geoms", [merged]):
                if part.is_empty or part.exterior is None:
                    continue
                prisms.append(
                    ([(float(x), float(y)) for x, y in part.exterior.coords], height)
                )
        if prisms:
            return prisms
    except (ValueError, TypeError, AttributeError):
        pass                                    # shapely 不可用/几何异常 → 退回逐圆
    return [(ring, _obstacle_height(o))
            for ring, o in zip(_circle_rings(obstacles), obstacles)]


def _write_world(root: Path, region: tuple[float, float, float, float],
                 obstacles: list[Obstacle]) -> None:
    """把区域与圆障碍写成库能读的 region.geojson + building/obstacles.geojson"""
    (root / "building").mkdir(parents=True, exist_ok=True)
    x0, y0, x1, y1 = region

    ring = [(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)]
    (root / "region.geojson").write_text(json.dumps({
        "type": "FeatureCollection",
        "features": [{
            "type": "Feature",
            "properties": {},
            "geometry": {"type": "Polygon",
                         "coordinates": [[list(_FRAME.to_lonlat(x, y)) for x, y in ring]]},
        }],
    }, ensure_ascii=False), encoding="utf-8")

    features = [
        {
            "type": "Feature",
            "properties": {"Height": height, "id": f"obstacle-{i}"},
            "geometry": {"type": "Polygon",
                         "coordinates": [[list(_FRAME.to_lonlat(x, y)) for x, y in ring_pts]]},
        }
        for i, (ring_pts, height) in enumerate(_obstacle_prisms(obstacles))
    ]

    if not features:
        # 库拒绝"零建筑"的世界：放一个区域外的小方块，位置远到不影响任何走廊
        d = _DUMMY_BUILDING_SIZE_M
        cx, cy = x0 - 500.0, y0 - 500.0
        box = [(cx, cy), (cx + d, cy), (cx + d, cy + d), (cx, cy + d), (cx, cy)]
        features.append({
            "type": "Feature",
            "properties": {"Height": 1.0, "id": "dummy"},
            "geometry": {"type": "Polygon",
                         "coordinates": [[list(_FRAME.to_lonlat(x, y)) for x, y in box]]},
        })

    (root / "building" / "obstacles.geojson").write_text(json.dumps(
        {"type": "FeatureCollection", "features": features},
        ensure_ascii=False), encoding="utf-8")


# ── ctx 缓存：一次创建、跨请求复用 ──────────────────────────

class _CtxEntry:
    __slots__ = ("ctx", "lock", "path")

    def __init__(self, ctx, path: Path) -> None:
        self.ctx = ctx
        self.path = path
        self.lock = threading.Lock()     # ctx.plan 不是并发安全的，串行化同一 ctx


_CACHE: OrderedDict[str, _CtxEntry] = OrderedDict()
_CACHE_LOCK = threading.Lock()
_STATS = {"hits": 0, "misses": 0, "evictions": 0}


def _cache_key(region: tuple[float, float, float, float], obstacles: list[Obstacle],
               params: dict) -> str:
    payload = {
        "region": [round(v, 3) for v in region],
        "obstacles": sorted(
            # 高度必须进键：顶高变了库里的棱柱就变了，命中旧 ctx 会按旧高度判定
            (round(o.center.x, 3), round(o.center.y, 3), round(o.radius, 3),
             round(float(o.center.z or 0.0), 3))
            for o in obstacles
        ),
        "params": params,
    }
    blob = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


def _build_context(key: str, region, obstacles, params,
                   od: float) -> _CtxEntry:
    path = _WORLD_ROOT / key
    _write_world(path, region, obstacles)
    x0, y0, x1, y1 = region
    cfg = {
        "world": {
            "root": str(path),
            "with_dem": False,                      # 本服务没有 DEM，地面按 0 处理
            "field_mode": "on_demand",              # 世界按请求合成，无法预建全域场
            "min_area_m2": 0.0,                     # 半径 < 0.65 m 的障碍也要保留
            "max_od_length_m": max(
                1000.0, 2.0 * max(od, math.hypot(x1 - x0, y1 - y0)),
            ),
        },
        "params": params,
    }
    return _CtxEntry(pp1.create_context(cfg), path)


def _get_context(region, obstacles, params, od: float) -> _CtxEntry:
    key = _cache_key(region, obstacles, params)
    with _CACHE_LOCK:
        entry = _CACHE.get(key)
        if entry is not None:
            _CACHE.move_to_end(key)
            _STATS["hits"] += 1
            return entry
        _STATS["misses"] += 1
        entry = _build_context(key, region, obstacles, params, od)
        _CACHE[key] = entry

        while len(_CACHE) > _CTX_CACHE_SIZE:
            _, old = _CACHE.popitem(last=False)
            _STATS["evictions"] += 1
            # 有请求正在用这个 ctx 就先留着目录，别删正在读的世界
            if old.lock.acquire(blocking=False):
                try:
                    shutil.rmtree(old.path, ignore_errors=True)
                finally:
                    old.lock.release()
        return entry


def cache_info() -> dict:
    """缓存命中统计（排障 / 测试用）"""
    with _CACHE_LOCK:
        return {"size": len(_CACHE), **_STATS}


def clear_cache() -> None:
    """清空 ctx 缓存并删除合成世界目录（测试用）"""
    with _CACHE_LOCK:
        _CACHE.clear()
        _STATS.update({"hits": 0, "misses": 0, "evictions": 0})
    shutil.rmtree(_WORLD_ROOT, ignore_errors=True)


# ── z 与结果 ──────────────────────────────────────────────

def _goal_roof(goal: Position, obstacles: list[Obstacle]) -> float:
    """覆盖终点的最高建筑顶高（米）；0 表示终点在空地或障碍没带高度信息"""
    roof = 0.0
    for obs in obstacles:
        if math.hypot(goal.x - obs.center.x, goal.y - obs.center.y) <= obs.radius:
            roof = max(roof, float(obs.center.z or 0.0))
    return roof


def _goal_z(goal: Position, obstacles: list[Obstacle],
            band: tuple[float, float]) -> float:
    """终点高度判定 —— 本服务的口径是"终点可以被楼挡住，但不许撞楼"：

    * 终点落在建筑内 ⇒ 抬到**楼顶 + 10 m**。显式给了更高高度就保留；
      给了更低高度也抬上来——终点在楼体内时按原高度飞就是撞楼，
      库会直接以 ``start_or_goal_blocked`` 拒绝，抬升是唯一能到达的方式。
    * 终点在空地 ⇒ 调用方给了高度原样用；没给就取 **10 m**（库的飞行带下限），
      并夹进调用方自定义的飞行带，免得"默认值"反被当成调用方口径错误报 400。

    注意楼顶 + 10 m 不夹飞行带：楼高超过飞行带上限就该报 ``out_of_flight_band``，
    静默压低等于把"这栋楼飞不过去"藏起来。
    """
    requested = float(goal.z or 0.0)
    roof = _goal_roof(goal, obstacles)
    if roof > 0.0:
        return max(requested, roof + GOAL_ROOF_CLEARANCE_M)
    if requested > 0.0:
        return requested
    lo, hi = band
    return min(max(_DEFAULT_GOAL_AGL_M, lo), hi)


def _abs_z(z: float | None, band: tuple[float, float]) -> float:
    """请求 z → 库要的绝对 z

    ``z <= 0`` 表示调用方没指定高度（本服务 z 默认 0），按 30 m 真高补；
    ``z > 0`` 原样当绝对高程，超出飞行带交给库报 ``out_of_flight_band``，
    不在这里静默夹取——夹了就看不出调用方口径错了。

    唯一例外是**浮点级越界**（``_BAND_EPS`` 以内）：多点航线的下一段起点
    取的是上一段轨迹末点的 z（如 9.99998），带上限正好卡在带边上，不夹就会
    把一条本来合法的航线误报成 ``out_of_flight_band``。
    """
    lo, hi = band
    if z is None or float(z) <= 0.0:
        return min(max(_DEFAULT_AGL_M, lo), hi)
    value = float(z)
    if lo - _BAND_EPS <= value < lo:
        return lo
    if hi < value <= hi + _BAND_EPS:
        return hi
    return value


def _raise_infeasible(res) -> None:
    code = res.failure_code.value
    status = 400 if code in _ENDPOINT_CODES else 422 if code in _NO_PATH_CODES else 500
    raise PathPlanningInfeasible(code, res.message or "规划不可行", status)


def _waypoints(res, offset: tuple[float, float]) -> list[Waypoint]:
    """库结果 → 本服务的航点（轨迹优先，几何路径兜底）"""
    ox, oy = offset
    points: list[tuple[float, float, float]] = []
    times: list[float] = []

    if res.trajectory is not None:
        pos = res.trajectory.position_enu
        ts = res.trajectory.t_s
        points = [(float(p[0]), float(p[1]), float(p[2])) for p in pos]
        times = [float(t) for t in ts]
    elif res.path_enu is not None:
        points = [(float(p[0]), float(p[1]), float(p[2])) for p in res.path_enu]
        times = [0.0] * len(points)

    stride = max(1, math.ceil(len(points) / _MAX_WAYPOINTS))
    picked = list(range(0, len(points), stride))
    if picked[-1] != len(points) - 1:
        picked.append(len(points) - 1)

    return [
        Waypoint(
            position=Position(x=points[i][0] + ox, y=points[i][1] + oy,
                              z=points[i][2]),
            arrival_time=max(0.0, times[i]),
        )
        for i in picked
    ]


def _meta(res, ctx, degraded: bool) -> dict:
    metrics = res.metrics_dict() or {}
    diagnostics = getattr(res, "diagnostics", None)
    return {
        "status": res.status.value,
        "failure_code": res.failure_code.value,
        "degraded": degraded,
        "length_m": metrics.get("length_m"),
        "duration_s": metrics.get("duration_s"),
        "min_clearance_m": metrics.get("min_clearance_m"),
        "params_hash": getattr(res, "params_hash", None),
        "dataset_digest": getattr(ctx, "dataset_digest", None),
        "warnings": list(getattr(diagnostics, "warnings", None) or []),
    }


def pp1_plan(
    start: Position,
    goal: Position,
    obstacles: list[Obstacle],
    bounds: dict | None = None,
    params: dict | None = None,
    grid_resolution: float | None = None,
    **kwargs,
) -> list[Waypoint]:
    """库的唯一入口：一条航段 → 航点列表（不可行抛 ``PathPlanningInfeasible``）

    注意 ``service.plan_path`` 把请求的 ``params`` 摊成关键字参数传进来，
    所以这里要把 ``kwargs`` 也并回参数表——否则拼错的键会被静默吞掉。
    """
    merged = dict(params or {})
    merged.update(kwargs)

    region = _region(start, goal, obstacles, bounds)
    half_width = _half_width(start, goal, obstacles, region)
    band = (pp1.defaults.DEFAULT_ALT_MIN_M, pp1.defaults.DEFAULT_ALT_MAX_M)

    user_params = _translate_params(merged, grid_resolution)
    auto: dict = {}
    # 只在调用方既没给半宽、也没给宽高比时才自动推走廊：显式 width_ratio 的优先级更高
    roi = user_params.get("roi") or {}
    if "half_width_m" not in roi and "width_ratio" not in roi:
        auto["roi"] = {"half_width_m": round(half_width, 3)}
    pp1_params = _merge_params(auto, user_params)

    od = math.hypot(goal.x - start.x, goal.y - start.y)
    entry = _get_context(region, obstacles, pp1_params, od)
    ctx = entry.ctx
    band = (ctx.params.agl_min_m, ctx.params.agl_max_m)
    ox, oy = region[0], region[1]

    with entry.lock:
        res = ctx.plan(
            (start.x - ox, start.y - oy),
            (goal.x - ox, goal.y - oy),
            _abs_z(start.z, band),
            goal_z_m=_goal_z(goal, obstacles, band),
        )

    if not res.ok:
        _raise_infeasible(res)

    degraded = res.trajectory is None
    if degraded and res.path_enu is None:
        raise PathPlanningInfeasible(
            res.failure_code.value,
            f"规划既无轨迹也无折线：{res.message}",
            500,
        )

    return WaypointList(_waypoints(res, (ox, oy)), _meta(res, ctx, degraded))
