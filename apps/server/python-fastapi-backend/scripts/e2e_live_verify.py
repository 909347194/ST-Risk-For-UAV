"""端到端验收 — 真实 HTTP 链路（Node :3000 / Python :8000）

验证 Phase 0–2 在**运行中的服务**上确实生效：
  1. `/uavs`：10 架同坐标、`base_id` 一致（Phase 0）
  2. Node `/airspace/plan`：从基站起飞规划到大昭寺（Phase 0 落点可用）
  3. Python `/tasks/allocate`：10 架 + 3 任务 → 架次与未分配原因（Phase 1/2）

不复用 GraphQL/直连 DB 的路径，全部走 HTTP，和前端看到的是同一条链。

用法（两个服务已起）：
    python scripts/e2e_live_verify.py
退出码 0 = 全部通过。
"""

from __future__ import annotations

import asyncio
import json
import math
import sys
from pathlib import Path

import asyncpg
import httpx

BACKEND_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_ROOT))

from src.utils.config import get_settings  # noqa: E402

NODE = "http://127.0.0.1:3000"
PY = "http://127.0.0.1:8000"
MODEL_ID = "lhasa_osm_v2"
BASE_ID = "base-lhasa-police"

TARGETS = [
    ("大昭寺", 91.1317544, 29.6529043, 1.0),
    ("布达拉宫", 91.1171, 29.6578, 5.0),
    ("罗布林卡", 91.0921, 29.6561, 7.0),
]


async def local_xy(conn: asyncpg.Connection, lon: float, lat: float) -> tuple[float, float]:
    row = await conn.fetchrow(
        """
        WITH m AS (SELECT origin_lon, origin_lat FROM airspace_models WHERE id = $3)
        SELECT ST_X(ST_Transform(ST_SetSRID(ST_MakePoint($1, $2), 4326), 32646))
                 - ST_X(ST_Transform(ST_SetSRID(ST_MakePoint(m.origin_lon, m.origin_lat), 4326), 32646)) AS x,
               ST_Y(ST_Transform(ST_SetSRID(ST_MakePoint($1, $2), 4326), 32646))
                 - ST_Y(ST_Transform(ST_SetSRID(ST_MakePoint(m.origin_lon, m.origin_lat), 4326), 32646)) AS y
        FROM m
        """,
        lon, lat, MODEL_ID,
    )
    return float(row["x"]), float(row["y"])


async def main() -> int:
    ok = True
    dsn = get_settings().database_url.replace("postgresql+asyncpg://", "postgresql://")
    conn = await asyncpg.connect(dsn)
    try:
        with httpx.Client(timeout=120.0) as client:
            print("== 1. 机队（Phase 0）==")
            uavs = client.get(f"{PY}/api/v1/uavs").json()
            items = uavs["uavs"]
            coords = {(round(u["position"]["x"], 1), round(u["position"]["y"], 1)) for u in items}
            with_base = sum(1 for u in items if u.get("base_id") == BASE_ID)
            print(f"  共 {uavs['total']} 架，不同坐标 {len(coords)} 个，挂 {BASE_ID} 的 {with_base} 架")
            ok &= len(items) == 10 and len(coords) == 1 and with_base == 10

            print("\n== 2. 从基站规划（Node → Python）==")
            base = await conn.fetchrow(
                "SELECT ST_X(position) AS x, ST_Y(position) AS y FROM bases WHERE id = $1", BASE_ID
            )
            bx, by = float(base["x"]), float(base["y"])
            # 反算基站经纬度：走 DB 的 ST_Transform，避免 PROJ_LIB 干扰
            row = await conn.fetchrow(
                """
                WITH m AS (
                  SELECT ST_Transform(ST_SetSRID(ST_MakePoint(origin_lon, origin_lat), 4326), 32646) AS o
                  FROM airspace_models WHERE id = $3
                )
                SELECT ST_X(ST_Transform(ST_SetSRID(ST_MakePoint(ST_X(m.o) + $1, ST_Y(m.o) + $2, 0), 32646), 4326)) AS lon,
                       ST_Y(ST_Transform(ST_SetSRID(ST_MakePoint(ST_X(m.o) + $1, ST_Y(m.o) + $2, 0), 32646), 4326)) AS lat
                FROM m
                """,
                bx, by, MODEL_ID,
            )
            start_lon, start_lat = float(row["lon"]), float(row["lat"])
            name, glon, glat, _ = TARGETS[0]
            plan = client.post(
                f"{NODE}/api/v1/airspace/plan",
                json={
                    "modelId": MODEL_ID,
                    "uavId": items[0]["id"],
                    "taskId": "e2e-1",
                    "start": {"lon": start_lon, "lat": start_lat, "alt": 0},
                    "goal": {"lon": glon, "lat": glat, "alt": 0},
                    "flightAltitude": 80,
                },
            )
            if plan.status_code not in (200, 201):   # 规划是「创建」资源，201 也正常
                ok = False
                print(f"  失败 {plan.status_code}: {plan.text[:200]}")
            else:
                body = plan.json()
                # Node 的响应是 { plan: { totalDistance, waypointCount, waypoints } }
                plan_body = body.get("plan") or body
                wps = plan_body.get("waypoints") or body.get("waypoints") or []
                dist = float(plan_body.get("totalDistance") or 0)
                print(f"  基站→{name}: 航点 {len(wps)}，距离 {dist:.0f} m，"
                      f"预计 {plan_body.get('estimatedTime')} s")
                ok &= len(wps) > 1

            print("\n== 3. 分配（Phase 1/2）==")
            tasks = []
            for name, lon, lat, payload in TARGETS:
                tx, ty = await local_xy(conn, lon, lat)
                tasks.append({
                    "id": f"e2e-{name}", "position": {"x": tx, "y": ty, "z": 0.0},
                    "priority": "medium", "payload_weight": payload, "time_limit": None,
                })
            resp = client.post(
                f"{PY}/api/v1/tasks/allocate",
                json={"uavs": items, "tasks": tasks, "algorithm": "hungarian"},
            )
            if resp.status_code != 200:
                ok = False
                print(f"  失败 {resp.status_code}: {resp.text[:300]}")
            else:
                body = resp.json()
                print(f"  未分配: {body.get('unassigned_tasks') or '无'}")
                for s in body.get("sorties", []):
                    print(f"  {s['uav_id']:<12} {' → '.join(s['task_ids']):<26}"
                          f"去 {s['go_distance']:6.0f} m  回 {s['return_distance']:6.0f} m  "
                          f"{s['total_energy']:5.0f} Wh  {'可行' if s['feasible'] else '不可行'}")
                # 档位匹配：1kg 该给小机、7kg 该给 8kg 机
                picked = {s["task_ids"][0]: s["uav_id"] for s in body.get("sorties", [])}
                print(f"  档位: 1kg→{picked.get('e2e-大昭寺')}  5kg→{picked.get('e2e-布达拉宫')}  "
                      f"7kg→{picked.get('e2e-罗布林卡')}")
                ok &= len(body.get("sorties", [])) == 3

        print("\n结果:", "通过" if ok else "有失败项")
        return 0 if ok else 1
    finally:
        await conn.close()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
