// 资源仓库 — 从 PostgreSQL 读可用无人机与充电站
//
// 坐标口径：uavs.position 是 geometry(PointZ,4326)，但本系统所有算法用的都是
// **局部米制平面坐标**（与空域模型的 x/y 同源）。因此这里只取 ST_X/ST_Y/ST_Z
// 的数值原样透传，不做 ST_Transform —— 库里存的就是算法坐标系下的值。

import { Injectable, Logger } from '@nestjs/common';
import type { SensorRatings } from '@/contracts/capabilities';
import { pgClient } from '@/db/engine';

export interface UavRow {
  id: string;
  position: { x: number; y: number; z: number };
  speed: number;
  max_payload: number;
  airframe_model?: string | null;
  sensors?: SensorRatings;
  battery: number;
  status: string;
  /** 所属基站；null = 使用机队默认基站 */
  base_id: string | null;
  /** 历史被派次数（allocation_items 统计），用于同档位机之间的轮转 */
  sortie_count: number;
}

export interface BaseRow {
  id: string;
  name: string;
  position: { x: number; y: number; z: number };
}

export interface StationRow {
  id: string;
  position: { x: number; y: number; z: number };
  power: number;
  slots: number;
}

@Injectable()
export class ResourceRepo {
  private readonly logger = new Logger(ResourceRepo.name);

  /** 可用无人机候选池（当前：status='idle' 全部） */
  async findCandidateUavs(): Promise<UavRow[]> {
    try {
      const rows = (await pgClient`
        SELECT u.id,
               ST_X(u.position) AS x,
               ST_Y(u.position) AS y,
               COALESCE(ST_Z(u.position), 0) AS z,
               u.speed, u.airframe_model, u.sensors, u.max_payload, u.battery, u.status, u.base_id,
               COALESCE(a.sortie_count, 0) AS sortie_count
        FROM uavs u
        LEFT JOIN (
          SELECT uav_id, count(*) AS sortie_count
          FROM allocation_items
          GROUP BY uav_id
        ) a ON a.uav_id = u.id
        WHERE u.status = 'idle'
        ORDER BY u.id
      `) as unknown as Record<string, unknown>[];
      return rows.map((r) => ({
        id: String(r.id),
        position: {
          x: Number(r.x),
          y: Number(r.y),
          z: Number(r.z ?? 0),
        },
        speed: Number(r.speed),
        max_payload: Number(r.max_payload),
        airframe_model: r.airframe_model as string | null,
        sensors: r.sensors as SensorRatings,
        battery: Number(r.battery),
        status: String(r.status),
        base_id: r.base_id === null || r.base_id === undefined ? null : String(r.base_id),
        sortie_count: Number(r.sortie_count ?? 0),
      }));
    } catch (err) {
      this.logger.warn(`读 uavs 失败，返回空池: ${(err as Error).message}`);
      return [];
    }
  }

  /** 基站列表（单基站场景下通常 1 条）；表未建时返回空数组，不抛错 */
  async findBases(): Promise<BaseRow[]> {
    try {
      const rows = (await pgClient`
        SELECT id,
               name,
               ST_X(position) AS x,
               ST_Y(position) AS y,
               COALESCE(ST_Z(position), 0) AS z
        FROM bases
        ORDER BY id
      `) as unknown as Record<string, unknown>[];
      return rows.map((r) => ({
        id: String(r.id),
        name: String(r.name),
        position: { x: Number(r.x), y: Number(r.y), z: Number(r.z ?? 0) },
      }));
    } catch (err) {
      this.logger.warn(`读 bases 失败，返回空: ${(err as Error).message}`);
      return [];
    }
  }

  /** 充电站列表；表未建时返回空数组（不抛错，交给 service 记 warning） */
  async findStations(): Promise<StationRow[]> {
    try {
      const exists = (await pgClient`
        SELECT to_regclass('public.charging_stations') IS NOT NULL AS ok
      `) as unknown as { ok: boolean }[];
      if (!exists[0]?.ok) return [];

      const rows = (await pgClient`
        SELECT id,
               ST_X(position) AS x,
               ST_Y(position) AS y,
               COALESCE(ST_Z(position), 0) AS z,
               power, slots
        FROM charging_stations
      `) as unknown as Record<string, unknown>[];
      return rows.map((r) => ({
        id: String(r.id),
        position: { x: Number(r.x), y: Number(r.y), z: Number(r.z ?? 0) },
        power: Number(r.power),
        slots: Number(r.slots ?? 1),
      }));
    } catch (err) {
      this.logger.warn(`读 charging_stations 失败，返回空: ${(err as Error).message}`);
      return [];
    }
  }
}
