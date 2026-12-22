// 空域模型仓储 —— 直接查 PostGIS（st_risk.airspace_*）
//
// 只取数值列：几何列走 WKB 还得解码，而规划只需要局部米制的圆心/半径。
// 经纬度 ↔ 局部米制的换算是 SQL 里的 ST_Transform，Node 侧不做投影。

import { pgClient } from '@/db/engine';

export interface AirspaceModelRow {
  id: string;
  name: string;
  source: string;
  srid: number;
  origin_lon: number;
  origin_lat: number;
  origin_x: number;
  origin_y: number;
  bbox_lon_min: number;
  bbox_lon_max: number;
  bbox_lat_min: number;
  bbox_lat_max: number;
  x_min: number;
  x_max: number;
  y_min: number;
  y_max: number;
  grid_res_m: number;
  obstacle_count: number;
  footprint_area_m2: number;
  max_height_m: number | null;
  p50_height_m: number | null;
  p95_height_m: number | null;
  built_cell_count: number;
  height_slices: Record<string, number>;
  params: Record<string, unknown>;
  notes: string | null;
}

export interface CircleRow {
  obstacle_id: string;
  height_m: number;
  cx: number;
  cy: number;
  r: number;
}

const MODEL_COLS = `
  id, name, source, srid, origin_lon, origin_lat, origin_x, origin_y,
  bbox_lon_min, bbox_lon_max, bbox_lat_min, bbox_lat_max,
  x_min, x_max, y_min, y_max, grid_res_m,
  obstacle_count, footprint_area_m2, max_height_m, p50_height_m, p95_height_m,
  built_cell_count, height_slices, params, notes
`;

export class AirspaceRepository {
  async listModels(): Promise<AirspaceModelRow[]> {
    return (await pgClient.unsafe(
      `SELECT ${MODEL_COLS} FROM airspace_models ORDER BY created_at DESC`,
    )) as unknown as AirspaceModelRow[];
  }

  async getModel(modelId: string): Promise<AirspaceModelRow | null> {
    const rows = (await pgClient.unsafe(
      `SELECT ${MODEL_COLS} FROM airspace_models WHERE id = $1`,
      [modelId],
    )) as unknown as AirspaceModelRow[];
    return rows[0] ?? null;
  }

  /** 经纬度 → 模型局部米制坐标 */
  async toLocal(modelId: string, lon: number, lat: number): Promise<{ x: number; y: number }> {
    const rows = (await pgClient`
      SELECT (ST_X(ST_Transform(ST_SetSRID(ST_MakePoint(${lon}, ${lat}), 4326), m.srid))
              - m.origin_x)::float8 AS x,
             (ST_Y(ST_Transform(ST_SetSRID(ST_MakePoint(${lon}, ${lat}), 4326), m.srid))
              - m.origin_y)::float8 AS y
      FROM airspace_models m WHERE m.id = ${modelId}
    `) as unknown as { x: number; y: number }[];
    if (!rows[0]) throw new Error(`空域模型不存在: ${modelId}`);
    return { x: rows[0].x, y: rows[0].y };
  }

  /** 局部米制航点批量 → 经纬度（一次 SQL，按序号回填） */
  async toLonLat(
    modelId: string,
    points: { x: number; y: number }[],
  ): Promise<{ lon: number; lat: number }[]> {
    if (points.length === 0) return [];
    const rows = (await pgClient`
      WITH pts AS (
        SELECT (e->>'i')::int AS i, (e->>'x')::float8 AS x, (e->>'y')::float8 AS y
        FROM jsonb_array_elements(${JSON.stringify(points.map((p, i) => ({ i, ...p })))}::jsonb) e
      )
      SELECT p.i,
             ST_X(ST_Transform(ST_SetSRID(ST_MakePoint(m.origin_x + p.x, m.origin_y + p.y),
                                          m.srid), 4326))::float8 AS lon,
             ST_Y(ST_Transform(ST_SetSRID(ST_MakePoint(m.origin_x + p.x, m.origin_y + p.y),
                                          m.srid), 4326))::float8 AS lat
      FROM pts p CROSS JOIN airspace_models m
      WHERE m.id = ${modelId}
      ORDER BY p.i
    `) as unknown as { i: number; lon: number; lat: number }[];
    return rows.map((r) => ({ lon: r.lon, lat: r.lat }));
  }

  /**
   * 规划用圆覆盖（airspace_obstacle_circles）
   *
   * 一栋狭长建筑用单个等面积圆覆盖不住，入库时已按足迹拆成若干保守圆；
   * 规划必须用这套圆，否则航段会擦过建筑端部。
   */
  async circles(
    modelId: string,
    bbox: { xMin: number; xMax: number; yMin: number; yMax: number },
    minHeight: number | null,
    limit: number,
  ): Promise<CircleRow[]> {
    const heightFilter = minHeight === null ? pgClient`` : pgClient`AND o.height_m >= ${minHeight}`;
    return (await pgClient`
      SELECT c.obstacle_id::text AS obstacle_id, o.height_m::float8 AS height_m,
             c.cx::float8 AS cx, c.cy::float8 AS cy, c.r::float8 AS r
      FROM airspace_obstacle_circles c
      JOIN airspace_obstacles o ON o.id = c.obstacle_id
      WHERE c.model_id = ${modelId}
        AND c.cx BETWEEN ${bbox.xMin} AND ${bbox.xMax}
        AND c.cy BETWEEN ${bbox.yMin} AND ${bbox.yMax}
        ${heightFilter}
      LIMIT ${limit}
    `) as unknown as CircleRow[];
  }

  /**
   * 单点净空：该点建筑顶高 + 局部米制坐标 + 周边 8 m 内最高建筑
   *
   * `nearby_max_m` 用来算「自动终点高度」：空地不是想飞 10 m 就能飞 10 m，
   * 老城街面上两侧 10 多米高的楼会让 10 m 高度净空不足（库直接报
   * start_or_goal_blocked），所以自动高度得按周边楼高抬。
   */
  async clearance(
    modelId: string,
    lon: number,
    lat: number,
  ): Promise<{
    clearance_m: number;
    x: number;
    y: number;
    nearby_max_m: number;
  } | null> {
    const rows = (await pgClient`
      WITH m AS (
        SELECT origin_x, origin_y, srid FROM airspace_models WHERE id = ${modelId}
      ),
      loc AS (
        SELECT (ST_X(ST_Transform(ST_SetSRID(ST_MakePoint(${lon}, ${lat}), 4326), m.srid)) - m.origin_x)::float8 AS x,
               (ST_Y(ST_Transform(ST_SetSRID(ST_MakePoint(${lon}, ${lat}), 4326), m.srid)) - m.origin_y)::float8 AS y
        FROM m
      )
      SELECT airspace_clearance_m(${modelId}, ${lon}, ${lat})::float8 AS clearance_m,
             loc.x, loc.y,
             COALESCE((
               SELECT MAX(o.height_m)
               FROM airspace_obstacle_circles c
               JOIN airspace_obstacles o ON o.id = c.obstacle_id, loc
               WHERE c.model_id = ${modelId}
                 AND sqrt((c.cx - loc.x) ^ 2 + (c.cy - loc.y) ^ 2) <= c.r + 8
             ), 0)::float8 AS nearby_max_m
      FROM loc
    `) as unknown as {
      clearance_m: number;
      x: number;
      y: number;
      nearby_max_m: number;
    }[];
    return rows[0] ?? null;
  }
}
