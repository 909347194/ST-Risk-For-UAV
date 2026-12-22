"""空域模型仓储 — PostgreSQL/PostGIS 只读实现

空域模型由离线脚本写入（scripts/build_airspace_lhasa.py），后端只读：
  airspace_models    模型元数据
  airspace_obstacles 逐栋障碍物（含局部米制 cx/cy/radius_m 普通数值列）
  airspace_cells     25 m 格网高度场（当前端点未使用，留作风险/覆盖分析）

只查数值列、不查几何列：SQLAlchemy 取 Geometry 会走 WKB，而规划只需要
局部米制圆的圆心与半径。
"""

from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker

_MODEL_COLS = """
    id, name, source, srid, origin_lon, origin_lat, origin_x, origin_y,
    bbox_lon_min, bbox_lon_max, bbox_lat_min, bbox_lat_max,
    x_min, x_max, y_min, y_max, grid_res_m,
    obstacle_count, footprint_area_m2, max_height_m, p50_height_m, p95_height_m,
    built_cell_count, height_slices, params, notes
"""

_OBSTACLE_COLS = """
    id, building_id, name, district, height_m, top_m, height_conf, area_m2,
    cx, cy, radius_m, radius_bbox_m
"""


class AirspaceDbRepository:
    def __init__(self, session_factory: async_sessionmaker) -> None:
        self._session_factory = session_factory

    # ── 模型 ──────────────────────────────────────────

    async def list_models(self) -> list[dict]:
        async with self._session_factory() as session:
            rows = (await session.execute(
                text(f"SELECT {_MODEL_COLS} FROM airspace_models ORDER BY created_at DESC")
            )).mappings().all()
        return [self._model_to_dict(r) for r in rows]

    async def get_model(self, model_id: str) -> dict | None:
        async with self._session_factory() as session:
            row = (await session.execute(
                text(f"SELECT {_MODEL_COLS} FROM airspace_models WHERE id = :mid"),
                {"mid": model_id},
            )).mappings().first()
        return self._model_to_dict(row) if row else None

    # ── 障碍物 ────────────────────────────────────────

    async def query_obstacles(
        self,
        model_id: str,
        x_min: float | None = None,
        x_max: float | None = None,
        y_min: float | None = None,
        y_max: float | None = None,
        min_height: float | None = None,
        radius_scale: float = 1.0,
        limit: int = 5000,
    ) -> list[dict]:
        """按局部米制包络 + 高度切片取障碍物（走 idx_airspace_obstacles_local）"""
        where = ["model_id = :mid"]
        params: dict = {"mid": model_id, "lim": limit, "k": radius_scale}
        if x_min is not None and x_max is not None:
            where.append("cx BETWEEN :x_min AND :x_max")
            params.update(x_min=x_min, x_max=x_max)
        if y_min is not None and y_max is not None:
            where.append("cy BETWEEN :y_min AND :y_max")
            params.update(y_min=y_min, y_max=y_max)
        if min_height is not None:
            where.append("height_m >= :min_height")
            params["min_height"] = min_height

        sql = text(f"""
            SELECT {_OBSTACLE_COLS},
                   (radius_m * :k)::double precision AS radius_scaled
            FROM airspace_obstacles
            WHERE {' AND '.join(where)}
            ORDER BY height_m DESC, id
            LIMIT :lim
        """)
        async with self._session_factory() as session:
            rows = (await session.execute(sql, params)).mappings().all()
        return [dict(r) for r in rows]

    async def query_circles(
        self,
        model_id: str,
        x_min: float,
        x_max: float,
        y_min: float,
        y_max: float,
        min_height: float | None = None,
        radius_scale: float = 1.0,
        limit: int = 40000,
    ) -> list[dict]:
        """规划用圆覆盖（airspace_obstacle_circles）

        一栋建筑在库里被拆成多个保守圆，规划只能吃这套圆 —— 单个等面积圆
        覆盖不住狭长足迹，航段会擦过建筑端部。
        """
        # 高度切片按需拼进 WHERE：写成 `:min_height::double` 会被 SQLAlchemy
        # 当成非法绑定名原样留下，asyncpg 直接报「语法错误 在 ':' 附近」。
        where = [
            "c.model_id = :mid",
            "c.cx BETWEEN :x_min AND :x_max",
            "c.cy BETWEEN :y_min AND :y_max",
        ]
        params: dict = {
            "mid": model_id, "x_min": x_min, "x_max": x_max,
            "y_min": y_min, "y_max": y_max, "k": radius_scale, "lim": limit,
        }
        if min_height is not None:
            where.append("o.height_m >= :min_height")
            params["min_height"] = min_height

        sql = text(f"""
            SELECT c.obstacle_id, c.cx, c.cy, (c.r * :k)::double precision AS r,
                   o.height_m, o.top_m
            FROM airspace_obstacle_circles c
            JOIN airspace_obstacles o ON o.id = c.obstacle_id
            WHERE {' AND '.join(where)}
            LIMIT :lim
        """)
        async with self._session_factory() as session:
            rows = (await session.execute(sql, params)).mappings().all()
        return [dict(r) for r in rows]

    async def clearance(self, model_id: str, lon: float, lat: float) -> dict:
        """点位净空：建筑顶高 + 该点局部米制坐标"""
        async with self._session_factory() as session:
            row = (await session.execute(text("""
                SELECT airspace_clearance_m(:mid, :lon, :lat) AS clearance_m,
                       (ST_X(ST_Transform(ST_SetSRID(ST_MakePoint(:lon, :lat), 4326), 32646))
                        - m.origin_x)::double precision AS x,
                       (ST_Y(ST_Transform(ST_SetSRID(ST_MakePoint(:lon, :lat), 4326), 32646))
                        - m.origin_y)::double precision AS y
                FROM airspace_models m WHERE m.id = :mid
            """), {"mid": model_id, "lon": lon, "lat": lat})).mappings().first()
        if row is None:
            return {}
        return dict(row)

    async def goal_clearance(self, model_id: str, x: float, y: float) -> dict:
        """终点处的高度画像：``{roof_m, nearby_m}``

        * ``roof_m``：该点所在建筑顶高（0 = 空地），用**真实足迹**判——
          规划用的圆按高度切过，低楼不在圆表里，拿圆判会把"终点在楼内"误判成空地；
        * ``nearby_m``：周边 8 m 内（按规划圆口径，圆本身已比足迹大）最高建筑。
          空地也要看它：老城街面 10 m 高度净空不足，直接给 10 会被库判
          ``start_or_goal_blocked``。与 Node 端 `auto_alt_m` 同口径。
        """
        async with self._session_factory() as session:
            row = (await session.execute(text("""
                WITH m AS (
                    SELECT origin_x, origin_y, srid FROM airspace_models WHERE id = :mid
                ),
                pt AS (
                    SELECT ST_Transform(
                               ST_SetSRID(ST_MakePoint(m.origin_x + :x, m.origin_y + :y), m.srid),
                               4326
                           ) AS g
                    FROM m
                )
                SELECT
                    COALESCE((
                        SELECT MAX(o.height_m) FROM airspace_obstacles o, pt
                        WHERE o.model_id = :mid AND ST_Intersects(o.footprint, pt.g)
                    ), 0.0) AS roof_m,
                    COALESCE((
                        SELECT MAX(o.height_m)
                        FROM airspace_obstacle_circles c
                        JOIN airspace_obstacles o ON o.id = c.obstacle_id
                        WHERE c.model_id = :mid
                          AND sqrt((c.cx - :x) ^ 2 + (c.cy - :y) ^ 2) <= c.r + 8
                    ), 0.0) AS nearby_m
            """), {"mid": model_id, "x": x, "y": y})).mappings().first()
        if row is None:
            return {"roof_m": 0.0, "nearby_m": 0.0}
        return {"roof_m": float(row["roof_m"]), "nearby_m": float(row["nearby_m"])}

    # ── 映射 ──────────────────────────────────────────

    @staticmethod
    def _model_to_dict(r) -> dict:
        d = dict(r)
        d["height_slices"] = {str(k): int(v) for k, v in (d.get("height_slices") or {}).items()}
        d["params"] = d.get("params") or {}
        d["frame"] = {
            "srid": d["srid"],
            "origin_lon": d["origin_lon"],
            "origin_lat": d["origin_lat"],
            "origin_x": d["origin_x"],
            "origin_y": d["origin_y"],
        }
        d["bounds"] = {
            "x_min": d["x_min"], "x_max": d["x_max"],
            "y_min": d["y_min"], "y_max": d["y_max"],
        }
        return d
