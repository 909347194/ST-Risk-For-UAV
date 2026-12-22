"""空域规划端到端自测 —— DB(PostGIS) → Node(:3000) → Python(:8000)

跑通一条真实航线并做三项校验：
  1. **链路**：Node 读库取障碍物 → 调 Python A* → 航点回经纬度
  2. **落库**：Python 的 /paths/plan 把结果写进 path_plans
  3. **几何**：用**真实建筑足迹**（不是等效圆）复核航线，给出最小净空

为什么必须复核：规划器只认「圆心+半径」，每栋建筑被压成等面积圆，
圆切掉的角部可能就是航线穿过的地方。只信圆的结果等于自证。

用法（两个服务都起好）：
    python scripts/e2e_airspace_plan.py
    python scripts/e2e_airspace_plan.py --alt 8 --grid 3 --model lhasa_osm_v2

退出码 0 = 全部通过。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import asyncpg

BACKEND_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_ROOT))

from src.utils.config import get_settings

NODE = "http://127.0.0.1:3000"
# 布达拉宫广场西侧 → 八廓街东南，横穿拉萨老城（净空均为 0 的街面点）
START = (91.1150, 29.6535)
GOAL = (91.1370, 29.6480)

_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # 忽略系统代理


def call(method: str, url: str, body: dict | None = None, timeout: int = 120):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method,
                                 headers={"Content-Type": "application/json"})
    try:
        with _opener.open(req, timeout=timeout) as r:
            return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "replace")
        try:
            return e.code, json.loads(raw)
        except json.JSONDecodeError:
            return e.code, {"detail": raw[:300]}


class Check:
    def __init__(self) -> None:
        self.rows: list[tuple[str, bool, str]] = []

    def add(self, name: str, ok: bool, note: str = "") -> None:
        self.rows.append((name, ok, note))
        print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f" — {note}" if note else ""))

    def summary(self) -> int:
        bad = [r for r in self.rows if not r[1]]
        print("\n" + "-" * 64)
        print(f"  {len(self.rows) - len(bad)}/{len(self.rows)} 项通过")
        return 0 if not bad else 1


def dsn() -> str:
    return get_settings().database_url.replace("postgresql+asyncpg://", "postgresql://")


async def verify_geometry(
    conn, model_id: str, waypoints: list[dict], min_height: float
) -> dict:
    """真实足迹复核：航线是否压到建筑、最小水平净空

    只统计 **高于飞行高度** 的建筑：低于飞行高度的建筑被飞越，不是碰撞。
    """
    pts = [{"i": i, "x": w["x"], "y": w["y"]} for i, w in enumerate(waypoints)]
    row = await conn.fetchrow(
        """
        WITH pts AS (
            SELECT (e->>'i')::int AS i, (e->>'x')::float8 AS x, (e->>'y')::float8 AS y
            FROM jsonb_array_elements($1::jsonb) e
        ), line AS (
            SELECT ST_SetSRID(
                       ST_MakeLine(ST_MakePoint(m.origin_x + p.x, m.origin_y + p.y) ORDER BY p.i),
                       m.srid) AS g,
                   m.origin_x, m.origin_y
            FROM pts p CROSS JOIN airspace_models m
            WHERE m.id = $2
            GROUP BY m.origin_x, m.origin_y, m.srid
        )
        SELECT ST_Length(g) AS len_m,
               (SELECT count(*) FROM airspace_obstacles o
                 WHERE o.model_id = $2 AND o.height_m >= $3
                   AND ST_Intersects(o.footprint_utm, g)) AS hits,
               (SELECT ST_Distance(o.footprint_utm, g) FROM airspace_obstacles o
                 WHERE o.model_id = $2 AND o.height_m >= $3
                 ORDER BY o.footprint_utm <-> g LIMIT 1) AS min_clear_m,
               (SELECT count(*) FROM airspace_obstacles o
                 WHERE o.model_id = $2 AND o.height_m < $3
                   AND ST_Intersects(o.footprint_utm, g)) AS flyover
        FROM line
        """,
        json.dumps(pts), model_id, min_height,
    )
    return dict(row)


async def main(args: argparse.Namespace) -> int:
    ck = Check()
    print(f"\n== 空域规划端到端自测（模型 {args.model}，飞行高度 {args.alt} m）==\n")

    # ── 1. 模型元数据（Node 直读库）──────────────────────────
    status, models = call("GET", f"{NODE}/api/v1/airspace/models")
    ck.add("GET /airspace/models", status == 200 and isinstance(models, list),
           f"HTTP {status}, {len(models) if isinstance(models, list) else 0} 个模型")
    model = next((m for m in (models or []) if m["id"] == args.model), None)
    if model is None:
        ck.add("模型存在", False, args.model)
        return ck.summary()

    # ── 2. 端点净空（应为 0，否则起终点落在建筑上）──────────
    for label, (lon, lat) in (("start", START), ("goal", GOAL)):
        status, d = call("GET", f"{NODE}/api/v1/airspace/models/{args.model}/clearance"
                                f"?lon={lon}&lat={lat}")
        ck.add(f"{label} 净空查询", status == 200 and d.get("clearance_m") == 0,
               f"clearance={d.get('clearance_m')} m")

    # ── 3. 规划（DB → Node → Python）────────────────────────
    task_id = f"e2e-airspace-{int(time.time())}"
    body = {
        "modelId": args.model,
        "uavId": "uav-e2e",
        "taskId": task_id,
        "start": {"lon": START[0], "lat": START[1], "alt": args.alt},
        "goal": {"lon": GOAL[0], "lat": GOAL[1], "alt": args.alt},
        "flightAltitude": args.alt,
        "gridResolution": args.grid,
        "searchMargin": args.margin,
        "radiusScale": args.radius_scale,
    }
    t0 = time.perf_counter()
    status, resp = call("POST", f"{NODE}/api/v1/airspace/plan", body)
    elapsed = time.perf_counter() - t0
    ck.add("POST /airspace/plan", status in (200, 201), f"HTTP {status}, {elapsed:.2f}s")
    if status not in (200, 201):
        print(f"     detail: {str(resp)[:300]}")
        return ck.summary()

    plan = resp["plan"]
    wps = plan["waypoints"]
    ck.add("航点数 > 2（确实绕障，不是直连兜底）", len(wps) > 2, f"{len(wps)} 个航点")
    ck.add("航点带经纬度回填", all(w["lon"] and w["lat"] for w in wps))
    ck.add("航点带巡航高度", all(abs(w["z"] - args.alt) < 1e-6 for w in wps),
           f"z={wps[0]['z']}")

    straight = math.hypot(
        (GOAL[0] - START[0]) * 111_320 * math.cos(math.radians(29.65)),
        (GOAL[1] - START[1]) * 110_574,
    )
    ck.add("总航程 ≥ 直线距离", plan["totalDistance"] >= straight * 0.98,
           f"{plan['totalDistance']:.0f} m vs 直线 {straight:.0f} m "
           f"(+{(plan['totalDistance'] / straight - 1) * 100:.1f}%)")

    # ── 4. 落库校验 ─────────────────────────────────────────
    conn = await asyncpg.connect(dsn())
    try:
        row = await conn.fetchrow(
            """SELECT id, algorithm, total_distance, duration_ms,
                      jsonb_array_length(waypoints) AS n
               FROM path_plans WHERE task_id=$1 ORDER BY id DESC LIMIT 1""",
            task_id,
        )
        ck.add("规划结果落入 path_plans", row is not None,
               f"id={row['id']}, {row['n']} 航点, {row['duration_ms']:.0f} ms" if row else "无记录")

        # ── 5. 真实足迹复核 ──────────────────────────────────
        geo = await verify_geometry(conn, args.model, wps, args.alt)
        ck.add("与高于飞行高度的建筑无相交", geo["hits"] == 0, f"{geo['hits']} 处相交")
        ck.add("最小水平净空 > 0", (geo["min_clear_m"] or 0) > 0,
               f"{geo['min_clear_m']:.2f} m")
        ck.add("飞越矮建筑（< 飞行高度）不计碰撞", True,
               f"{geo['flyover']} 栋低于 {args.alt:g} m 的建筑被飞越")
        print(f"\n  统计: 障碍物 {resp['obstacleCount']} 栋 / 航程 {plan['totalDistance']:.0f} m "
              f"/ 航点 {len(wps)} / 耗时 {elapsed:.2f}s")
    finally:
        await conn.close()

    return ck.summary()


if __name__ == "__main__":
    if sys.platform == "win32":
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="空域规划端到端自测")
    ap.add_argument("--model", default="lhasa_osm_v2")
    ap.add_argument("--alt", type=float, default=8.0, help="飞行高度 AGL（米）")
    ap.add_argument("--grid", type=float, default=3.0, help="栅格分辨率（米）")
    ap.add_argument("--margin", type=float, default=150.0, help="包络外扩（米）")
    ap.add_argument("--radius-scale", type=float, default=1.2,
                    help="障碍圆膨胀系数（与 Node DTO 默认一致；1.0 = 不留安全余量）")
    raise SystemExit(asyncio.run(main(ap.parse_args())))
