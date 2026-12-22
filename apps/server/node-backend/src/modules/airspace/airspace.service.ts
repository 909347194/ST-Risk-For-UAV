// 空域编排 Service — DB 取障碍物 → Python 规划 → 结果回经纬度
//
// 链路：PostGIS(airspace_obstacles) → 本服务组装 payload → Python /paths/plan
//       → 航点回填经纬度 → 返回。Python 端不碰库，Node 端不做投影。

import { BadGatewayException, Injectable, NotFoundException } from '@nestjs/common';
import { PythonBackendClient } from '@/clients';
import { AirspaceRepository } from './repositories/airspace.repo';
import type { AirspacePlanInput, AirspacePlanRouteInput } from './dto/airspace-plan.dto';

const CIRCLE_LIMIT = 40000;

/** 两点水平距离（米），用等距圆柱近似 —— 只用来判「是不是同一个点」，1 m 级足够 */
function distanceM(a: { lon: number; lat: number }, b: { lon: number; lat: number }): number {
  const rad = Math.PI / 180;
  const dLat = (b.lat - a.lat) * rad;
  const dLon = (b.lon - a.lon) * rad * Math.cos(((a.lat + b.lat) / 2) * rad);
  return Math.hypot(dLat, dLon) * 6371000;
}

interface PyWaypoint {
  position: { x: number; y: number; z: number };
  arrival_time: number;
}

interface PyPlanResponse {
  plan: {
    uav_id: string;
    task_id: string;
    waypoints: PyWaypoint[];
    total_distance: number;
    estimated_time: number;
  };
  algorithm_used: string;
}

export interface PlanOut {
  modelId: string;
  algorithm: string;
  flightAltitude: number | null;
  obstacleCount: number;
  circleCount: number;
  boundsLocal: { x_min: number; x_max: number; y_min: number; y_max: number };
  start: { x: number; y: number; lon: number; lat: number };
  /** z = 实际执行的终点高度（楼内已抬到楼顶 + 10 m，空地未给高度为 10 m） */
  goal: { x: number; y: number; z: number; lon: number; lat: number };
  plan: {
    uavId: string;
    taskId: string;
    totalDistance: number;
    estimatedTime: number;
    waypointCount: number;
    waypoints: Array<{
      x: number;
      y: number;
      z: number;
      lon: number | null;
      lat: number | null;
      arrivalTime: number;
    }>;
  };
}

export interface RouteLegOut {
  index: number;
  kind: 'go' | 'return';
  /** 去程时对应的停靠点序号（0 起），返航段为 null */
  targetIndex: number | null;
  from: { lon: number; lat: number; x: number; y: number };
  to: { lon: number; lat: number; x: number; y: number };
  distance: number;
  estimatedTime: number;
  waypointCount: number;
  obstacleCount: number;
  algorithm: string;
  waypoints: PlanOut['plan']['waypoints'];
}

@Injectable()
export class AirspaceService {
  constructor(
    private readonly repo: AirspaceRepository,
    private readonly pythonClient: PythonBackendClient,
  ) {}

  async listModels() {
    return (await this.repo.listModels()).map((m) => this.toModelDto(m));
  }

  async getModel(modelId: string) {
    const m = await this.repo.getModel(modelId);
    if (!m) throw new NotFoundException(`空域模型不存在: ${modelId}`);
    return {
      ...this.toModelDto(m),
      bbox: {
        lonMin: m.bbox_lon_min, lonMax: m.bbox_lon_max,
        latMin: m.bbox_lat_min, latMax: m.bbox_lat_max,
      },
      heightSlices: m.height_slices,
      params: m.params,
      notes: m.notes,
    };
  }

  async clearance(modelId: string, lon: number, lat: number) {
    if (!(await this.repo.getModel(modelId))) {
      throw new NotFoundException(`空域模型不存在: ${modelId}`);
    }
    const row = await this.repo.clearance(modelId, lon, lat);
    if (!row) throw new NotFoundException(`空域模型不存在: ${modelId}`);
    // 自动高度：楼内 → 楼顶 + 10 m；空地 → 周边最高楼 + 10 m（至少 10 m）
    const roof = Math.max(0, row.clearance_m ?? 0);
    const nearby = Math.max(0, row.nearby_max_m ?? 0);
    const autoAltM = roof > 0 ? roof + 10 : Math.max(10, Math.ceil(nearby) + 10);
    return { modelId, lon, lat, ...row, auto_alt_m: autoAltM };
  }

  /** 从库里取障碍物 → 交 Python 规划 → 航点回经纬度 */
  async plan(input: AirspacePlanInput): Promise<PlanOut> {
    const model = await this.repo.getModel(input.modelId);
    if (!model) throw new NotFoundException(`空域模型不存在: ${input.modelId}`);

    const [start, goal] = await Promise.all([
      this.repo.toLocal(input.modelId, input.start.lon, input.start.lat),
      this.repo.toLocal(input.modelId, input.goal.lon, input.goal.lat),
    ]);

    const margin = input.searchMargin;
    const bounds = {
      x_min: Math.min(start.x, goal.x) - margin,
      x_max: Math.max(start.x, goal.x) + margin,
      y_min: Math.min(start.y, goal.y) - margin,
      y_max: Math.max(start.y, goal.y) + margin,
    };

    // 终点判定：任务点（POI 质心）常落在建筑足迹内，终点高度必须过楼顶，否则
    // 规划器会以 start_or_goal_blocked 直接拒绝。这里按库里的**真实足迹**查一次，
    // 不受 flightAltitude 高度切片影响（低于巡航高度的楼也要算）；与 Python 侧同口径：
    // 楼内 → max(调用方高度, 楼顶 + 10 m)；空地 → 周边最高楼 + 10 m（至少 10 m）。
    const goalInfo = await this.repo.clearance(
      input.modelId, input.goal.lon, input.goal.lat,
    );
    const goalRoof = Math.max(0, goalInfo?.clearance_m ?? 0);
    const nearby = Math.max(0, goalInfo?.nearby_max_m ?? 0);
    // 空地也得看周边楼：老城街面 10 m 高度净空不足，库会直接报 start_or_goal_blocked
    const autoOpenAlt = Math.max(10, Math.ceil(nearby) + 10);
    const autoAlt = goalRoof > 0 ? goalRoof + 10 : autoOpenAlt;
    const goalAlt = input.goal.alt > 0
      ? Math.max(input.goal.alt, goalRoof > 0 ? goalRoof + 10 : 0)
      : autoAlt;

    // 高度切片按**航线实际会经过的最低高度**取，而不是巡航高度：
    // 终点要下降到楼顶/地面时，低于巡航高度的楼同样是障碍，只按 flightAltitude
    // 切会把它们全滤掉 —— 规划器看不见楼就直飞，最后那段就穿楼了。
    // 预留 5 m 净空余量（与库的 vehicle.clearance_m 同量级），安全侧多带一点。
    const startAlt = input.start.alt > 0 ? input.start.alt : (input.flightAltitude ?? 0);
    const floors = [startAlt, goalAlt, input.flightAltitude ?? 0].filter((v) => v > 0);
    const minHeight = floors.length > 0 ? Math.max(0, Math.min(...floors) - 5) : null;

    const circles = await this.repo.circles(
      input.modelId,
      { xMin: bounds.x_min, xMax: bounds.x_max, yMin: bounds.y_min, yMax: bounds.y_max },
      minHeight,
      CIRCLE_LIMIT,
    );
    if (circles.length >= CIRCLE_LIMIT) {
      throw new BadGatewayException(
        `包络内障碍圆超过 ${CIRCLE_LIMIT} 个，请缩小 searchMargin 或提高 flightAltitude`,
      );
    }
    const buildingIds = new Set(circles.map((c) => c.obstacle_id));

    const payload = {
      uav_id: input.uavId,
      task_id: input.taskId,
      start: { x: start.x, y: start.y, z: input.start.alt },
      goal: { x: goal.x, y: goal.y, z: goalAlt },
      obstacles: circles.map((c) => ({
        center: { x: c.cx, y: c.cy, z: c.height_m },
        radius: c.r * input.radiusScale,
      })),
      speed: input.speed,
      algorithm: input.algorithm,
      grid_resolution: input.gridResolution,
      bounds,
    };

    let result: PyPlanResponse;
    try {
      result = (await this.pythonClient.planPath(payload)) as PyPlanResponse;
    } catch (err) {
      // Python 的无解/参数错误要原样传给前端，不能吞成 500
      throw new BadGatewayException(
        err instanceof Error ? err.message : 'Python 规划服务调用失败',
      );
    }

    const lls = await this.repo.toLonLat(
      input.modelId,
      result.plan.waypoints.map((w) => ({ x: w.position.x, y: w.position.y })),
    );

    return {
      modelId: input.modelId,
      algorithm: result.algorithm_used,
      flightAltitude: input.flightAltitude ?? null,
      obstacleCount: buildingIds.size,
      circleCount: circles.length,
      boundsLocal: bounds,
      start: { ...start, lon: input.start.lon, lat: input.start.lat },
      goal: {
        ...goal,
        z: result.plan.waypoints[result.plan.waypoints.length - 1]?.position.z ?? goalAlt,
        lon: input.goal.lon,
        lat: input.goal.lat,
      },
      plan: {
        uavId: result.plan.uav_id,
        taskId: result.plan.task_id,
        totalDistance: result.plan.total_distance,
        estimatedTime: result.plan.estimated_time,
        waypointCount: result.plan.waypoints.length,
        // 规划器是二维切片，返回的 z 恒为 0；补成巡航高度，前端才能直接画三维航线
        waypoints: result.plan.waypoints.map((w, i) => ({
          x: w.position.x,
          y: w.position.y,
          z: w.position.z > 0 ? w.position.z : (input.flightAltitude ?? 0),
          lon: lls[i]?.lon ?? null,
          lat: lls[i]?.lat ?? null,
          arrivalTime: w.arrival_time,
        })),
      },
    };
  }

  /**
   * 多点航线（单机巡飞）：start → stops[0] → … → stops[n-1] →（可选）start。
   *
   * 每个航段单独调 Python 规划（同一套障碍圆 / 同一套算法参数），再按顺序拼成
   * 一条完整航线。分配器只算「机 → 点」的一段，返航段和中间停靠只能在这里补，
   * 否则前端永远画不出「一架机依次过三个点再回来」。
   */
  async planRoute(input: AirspacePlanRouteInput) {
    const alt = input.flightAltitude ?? 80;
    const start = { ...input.start, alt: input.start.alt || alt };
    // 停靠点高度**不要**默认填巡航高度：0 = 没指定，交给 plan() 按「终点与建筑的关系」
    // 判定（楼内 → 楼顶 + 10，空地 → 10）。巡航高度只用于起点与高度切片。
    const rawStops = input.stops.map((s, i) => ({ ...s, alt: s.alt ?? 0, sourceIndex: i }));

    // 与上一点重合（<1 m）的停靠点跳过：Python 拒绝零长度航段，
    // 而「机正好停在该点上再巡航该点」这种输入是常见的。
    const stops: Array<typeof rawStops[number]> = [];
    for (const stop of rawStops) {
      if (distanceM(stop, start) < 1) continue;
      const prev = stops[stops.length - 1];
      if (prev && distanceM(prev, stop) < 1) continue;
      stops.push(stop);
    }
    if (stops.length === 0) {
      throw new BadGatewayException('所有停靠点都与起点重合，没有可规划的航段');
    }

    const legs: RouteLegOut[] = [];
    let cursor = start;
    for (const stop of stops) {
      const leg = await this.plan({ ...input, start: cursor, goal: stop });
      legs.push(this.toLeg(legs.length, 'go', stop.sourceIndex, cursor, stop, leg));
      // 下一段从"本段实际到达高度"起飞，而不是停靠点请求里的 0：
      // 否则第二段起点会退回默认真高，和上一段终点对不上
      cursor = { ...stop, alt: leg.goal.z };
    }
    if (input.returnToStart && distanceM(cursor, start) >= 1) {
      const leg = await this.plan({ ...input, start: cursor, goal: start });
      legs.push(this.toLeg(legs.length, 'return', null, cursor, start, leg));
    }

    // 相邻两段首尾是同一个点，拼总航点表时去掉重复，免得航点数虚高
    const waypoints: RouteLegOut['waypoints'] = [];
    for (const leg of legs) {
      for (const w of leg.waypoints) {
        const last = waypoints[waypoints.length - 1];
        if (last && Math.abs(last.x - w.x) < 1e-6 && Math.abs(last.y - w.y) < 1e-6) continue;
        waypoints.push(w);
      }
    }

    return {
      modelId: input.modelId,
      uavId: input.uavId,
      taskId: input.taskId,
      algorithm: legs[0]?.algorithm ?? input.algorithm,
      flightAltitude: input.flightAltitude ?? null,
      returnToStart: input.returnToStart && legs.some((l) => l.kind === 'return'),
      totalDistance: legs.reduce((sum, l) => sum + l.distance, 0),
      estimatedTime: legs.reduce((sum, l) => sum + l.estimatedTime, 0),
      waypointCount: waypoints.length,
      stops: stops.map((s) => ({
        index: s.sourceIndex + 1,
        lon: s.lon,
        lat: s.lat,
        x: legs.find((l) => l.kind === 'go' && l.targetIndex === s.sourceIndex)?.to.x ?? 0,
        y: legs.find((l) => l.kind === 'go' && l.targetIndex === s.sourceIndex)?.to.y ?? 0,
      })),
      legs,
      waypoints,
    };
  }

  private toLeg(
    index: number,
    kind: 'go' | 'return',
    targetIndex: number | null,
    from: { lon: number; lat: number },
    to: { lon: number; lat: number },
    leg: PlanOut,
  ): RouteLegOut {
    return {
      index,
      kind,
      targetIndex,
      from: { lon: from.lon, lat: from.lat, x: leg.start.x, y: leg.start.y },
      to: { lon: to.lon, lat: to.lat, x: leg.goal.x, y: leg.goal.y },
      distance: leg.plan.totalDistance,
      estimatedTime: leg.plan.estimatedTime,
      waypointCount: leg.plan.waypointCount,
      obstacleCount: leg.obstacleCount,
      algorithm: leg.algorithm,
      waypoints: leg.plan.waypoints,
    };
  }

  private toModelDto(m: Awaited<ReturnType<AirspaceRepository['getModel']>>) {
    if (!m) return null;
    return {
      id: m.id,
      name: m.name,
      source: m.source,
      obstacleCount: m.obstacle_count,
      footprintAreaM2: m.footprint_area_m2,
      maxHeightM: m.max_height_m,
      p50HeightM: m.p50_height_m,
      p95HeightM: m.p95_height_m,
      gridResM: m.grid_res_m,
      builtCellCount: m.built_cell_count,
      frame: {
        srid: m.srid,
        originLon: m.origin_lon,
        originLat: m.origin_lat,
        originX: m.origin_x,
        originY: m.origin_y,
      },
      bounds: { xMin: m.x_min, xMax: m.x_max, yMin: m.y_min, yMax: m.y_max },
    };
  }
}
