// POI 地名仓库 — 自然语言里的地名 → 真实坐标
//
// 数据源：PostGIS 表 `pois`（1368+ 条拉萨地名，见 python 的
// scripts/seed_pois_lhasa.py）。这是 NL 流程唯一允许产生坐标的地方 ——
// LLM 不许编坐标，它只能给地名。
//
// 匹配分三档，命中即止：
//   1. name_norm 全等           "色拉寺" → 色拉寺
//   2. aliases 数组命中         "布达拉宫" → 布达拉宫（alt_name 里有）
//   3. name_norm 互相包含       "大昭寺" → 大昭寺 ཇོ་ཁང།；"八廓街" → 八廓街道…
//
// 坐标口径：返回 lon/lat（WGS84）与 x/y（局部米制，EPSG:32646 减原点），
// 算法只吃后者，前端画图用前者。

import { Injectable, Logger } from '@nestjs/common';
import { pgClient } from '@/db/engine';

/** 与 python scripts/seed_pois_lhasa.py 的 ORIGIN_LON/LAT 必须一致 */
const ORIGIN_LON = 91.13;
const ORIGIN_LAT = 29.65;

/** 归一化：NFKC → 小写 → 只留中文/字母/数字（与 python `norm()` 同口径） */
export function normPlace(s: string | null | undefined): string {
  if (!s) return '';
  return s
    .normalize('NFKC')
    .toLowerCase()
    .replace(/[^0-9a-z\u4e00-\u9fff]+/g, '');
}

/** 括号前的核心名：7天优品酒店(拉萨大昭寺店) → 7天优品酒店 */
export function corePlace(s: string | null | undefined): string {
  if (!s) return '';
  const t = s.normalize('NFKC');
  const i = t.search(/[(（]/);
  return i > 0 ? t.slice(0, i) : t;
}

export interface PoiHit {
  id: string;
  /** 库里的正式名（可能带藏文，如「大昭寺 ཇོ་ཁང།」） */
  name: string;
  category: string | null;
  lon: number;
  lat: number;
  /** 局部米制（算法坐标） */
  x: number;
  y: number;
  /** 命中的方式，便于前端解释"为什么落在这里" */
  match: 'exact' | 'alias' | 'fuzzy';
}

interface PoiRow {
  q: string;
  id: string;
  name: string;
  category: string | null;
  lon: number;
  lat: number;
  x: number;
  y: number;
  match: string;
}

@Injectable()
export class PoiRepo {
  private readonly logger = new Logger(PoiRepo.name);

  /**
   * 批量解析地名。返回 Map 的键是**归一化后**的地名，
   * 未命中的键值为 null（由上层决定报错还是兜底）。
   */
  async resolve(placeNames: string[]): Promise<Map<string, PoiHit | null>> {
    const queries = placeNames.map((n) => normPlace(corePlace(n))).filter((n) => n.length >= 2);
    const out = new Map<string, PoiHit | null>();
    for (const n of queries) out.set(n, null);
    if (queries.length === 0) return out;

    let rows: PoiRow[] = [];
    try {
      rows = (await pgClient`
        WITH q AS (
               SELECT DISTINCT value AS q
               FROM jsonb_array_elements_text(${JSON.stringify(queries)}::jsonb)
             ),
             o AS (
               SELECT ST_X(ST_Transform(ST_SetSRID(ST_MakePoint(${ORIGIN_LON}, ${ORIGIN_LAT}), 4326), 32646)) AS ox,
                      ST_Y(ST_Transform(ST_SetSRID(ST_MakePoint(${ORIGIN_LON}, ${ORIGIN_LAT}), 4326), 32646)) AS oy
             )
        SELECT q.q,
               p.id, p.name, p.category, p.lon, p.lat,
               ST_X(ST_Transform(ST_SetSRID(ST_MakePoint(p.lon, p.lat, 0), 4326), 32646)) - o.ox AS x,
               ST_Y(ST_Transform(ST_SetSRID(ST_MakePoint(p.lon, p.lat, 0), 4326), 32646)) - o.oy AS y,
               CASE
                 WHEN p.name_norm = q.q THEN 'exact'
                 WHEN q.q = ANY(p.aliases) THEN 'alias'
                 ELSE 'fuzzy'
               END AS match
        FROM q
        LEFT JOIN LATERAL (
          SELECT p.*
          FROM pois p
          WHERE p.name_norm = q.q
             OR q.q = ANY(p.aliases)
             OR p.name_norm LIKE '%' || q.q || '%'
             OR q.q LIKE '%' || p.name_norm || '%'
          ORDER BY (p.name_norm = q.q) DESC,
                   (q.q = ANY(p.aliases)) DESC,
                   (p.name_norm LIKE q.q || '%') DESC,
                   length(p.name_norm) ASC
          LIMIT 1
        ) p ON true
        CROSS JOIN o
      `) as unknown as PoiRow[];
    } catch (err) {
      this.logger.warn(`POI 查询失败: ${(err as Error).message}`);
      return out;
    }

    for (const r of rows) {
      if (!r.id) continue;
      out.set(r.q, {
        id: r.id,
        name: r.name,
        category: r.category,
        lon: Number(r.lon),
        lat: Number(r.lat),
        x: Number(r.x),
        y: Number(r.y),
        match: r.match as PoiHit['match'],
      });
    }
    return out;
  }

  /** 未命中时给候选：按名字前缀找几个相似地名，帮用户改口 */
  async suggest(placeName: string, limit = 5): Promise<string[]> {
    const n = normPlace(corePlace(placeName));
    if (n.length < 2) return [];
    const head = n.slice(0, 2);
    try {
      const rows = (await pgClient`
        SELECT name FROM pois
        WHERE name_norm LIKE ${head + '%'} OR name_norm LIKE ${'%' + head + '%'}
        ORDER BY (name_norm LIKE ${head + '%'}) DESC, length(name_norm) ASC
        LIMIT ${limit}
      `) as unknown as { name: string }[];
      return rows.map((r) => r.name);
    } catch {
      return [];
    }
  }
}
