// 空域规划 DTO — Zod 校验

import { z } from 'zod';

const GeoPoint = z.object({
  lon: z.number().min(-180).max(180),
  lat: z.number().min(-90).max(90),
  alt: z.number().nonnegative().default(0),
});

export const AirspacePlanDto = z.object({
  modelId: z.string().min(1).default('lhasa_osm_v2'),
  uavId: z.string().min(1).default('uav-01'),
  taskId: z.string().min(1).default('task-01'),
  start: GeoPoint,
  goal: GeoPoint,
  /** 飞行高度 AGL（米）。给定时只有高于它的建筑构成障碍 */
  flightAltitude: z.number().positive().max(500).optional(),
  gridResolution: z.number().positive().max(50).default(3),
  searchMargin: z.number().positive().max(5000).default(150),
  /** 障碍圆膨胀系数。1.0 = 只用足迹覆盖圆；1.2 是实测校准的安全余量
   *  （拉萨老城 2.4 km 航线：净空 1.6 m → 3.7 m，航程仅多 5 m） */
  radiusScale: z.number().positive().max(3).default(1.2),
  algorithm: z.enum(['astar', 'rrt']).default('astar'),
  speed: z.number().positive().max(100).default(10),
});

export type AirspacePlanInput = z.infer<typeof AirspacePlanDto>;

/** 多点航线：起点 → stops 依次经过 → 可选返航回起点（单机巡飞） */
export const AirspacePlanRouteDto = z.object({
  modelId: z.string().min(1).default('lhasa_osm_v2'),
  uavId: z.string().min(1).default('uav-01'),
  taskId: z.string().min(1).default('task-01'),
  start: GeoPoint,
  stops: z.array(GeoPoint).min(1).max(12),
  /** true = 飞完最后一个点再飞回 start（返航段），false = 停在最后一点 */
  returnToStart: z.boolean().default(true),
  flightAltitude: z.number().positive().max(500).optional(),
  gridResolution: z.number().positive().max(50).default(3),
  searchMargin: z.number().positive().max(5000).default(150),
  radiusScale: z.number().positive().max(3).default(1.2),
  algorithm: z.enum(['astar', 'rrt']).default('astar'),
  speed: z.number().positive().max(100).default(10),
});

export type AirspacePlanRouteInput = z.infer<typeof AirspacePlanRouteDto>;
