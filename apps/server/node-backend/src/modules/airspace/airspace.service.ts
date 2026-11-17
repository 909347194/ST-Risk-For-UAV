// 空域编排 Service — DB 取障碍物 → Python 规划 → 结果回经纬度
//
// 链路：PostGIS(airspace_obstacles) → 本服务组装 payload → Python /paths/plan
//       → 航点回填经纬度 → 返回。Python 端不碰库，Node 端不做投影。

import { BadGatewayException, Injectable, NotFoundException } from '@nestjs/common';
import { PythonBackendClient } from '@/clients';
import { AirspaceRepository } from './repositories/airspace.repo';
import type { AirspacePlanInput } from './dto/airspace-plan.dto';

const CIRCLE_LIMIT = 40000;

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
    return { modelId, lon, lat, ...row };
  }

  /** 从库里取障碍物 → 交 Python 规划 → 航点回经纬度 */
  async plan(input: AirspacePlanInput) {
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

    const circles = await this.repo.circles(
      input.modelId,
      { xMin: bounds.x_min, xMax: bounds.x_max, yMin: bounds.y_min, yMax: bounds.y_max },
      input.flightAltitude ?? null,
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
      goal: { x: goal.x, y: goal.y, z: input.goal.alt },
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
      goal: { ...goal, lon: input.goal.lon, lat: input.goal.lat },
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
