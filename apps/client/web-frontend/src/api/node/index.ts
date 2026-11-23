// Node 后端 API 客户端 — 空域模型 / 航线规划 / 自然语言解析
//
// 前端不直接调 Python 的空域规划：Node 负责 PostGIS 取障碍圆、航点回填经纬度，
// 返回的 waypoint 自带 lon/lat，地图可以直接画。

import { createHttpClient } from '../http';
import type {
  AirspaceModel,
  AirspaceModelDetail,
  ClearanceResult,
  ParseResult,
  PlanResult,
  PlanRouteResult,
} from '../types';

const http = createHttpClient('/api/v1', 60000);

export interface PlanParams {
  modelId: string;
  uavId: string;
  taskId: string;
  start: { lon: number; lat: number; alt: number };
  goal: { lon: number; lat: number; alt: number };
  flightAltitude?: number;
  gridResolution?: number;
  searchMargin?: number;
  radiusScale?: number;
  algorithm?: 'astar' | 'rrt';
  speed?: number;
}

export interface PlanRouteParams {
  modelId: string;
  uavId: string;
  taskId: string;
  start: { lon: number; lat: number; alt: number };
  /** 依次经过的停靠点 */
  stops: Array<{ lon: number; lat: number; alt: number }>;
  /** true = 飞完最后一个点回起点（返航段） */
  returnToStart?: boolean;
  flightAltitude?: number;
  gridResolution?: number;
  searchMargin?: number;
  radiusScale?: number;
  algorithm?: 'astar' | 'rrt';
  speed?: number;
}

export const nodeApi = {
  health() {
    return http.get<{ status: string }>('/health').then((r) => r.data);
  },

  listAirspaceModels() {
    return http.get<AirspaceModel[]>('/airspace/models').then((r) => r.data);
  },

  getAirspaceModel(modelId: string) {
    return http.get<AirspaceModelDetail>(`/airspace/models/${modelId}`).then((r) => r.data);
  },

  clearance(modelId: string, lon: number, lat: number) {
    return http
      .get<ClearanceResult>(`/airspace/models/${modelId}/clearance`, { params: { lon, lat } })
      .then((r) => r.data);
  },

  plan(params: PlanParams) {
    return http.post<PlanResult>('/airspace/plan', params).then((r) => r.data);
  },

  /** 一架机依次飞多个点（可选返航）—— 单机巡回的唯一正确入口 */
  planRoute(params: PlanRouteParams) {
    return http.post<PlanRouteResult>('/airspace/plan-route', params).then((r) => r.data);
  },

  parseInstruction(instruction: string, options: { execute?: boolean; algorithm?: string } = {}) {
    return http
      .post<ParseResult>('/nl/parse', {
        instruction,
        execute: options.execute ?? false,
        ...(options.algorithm ? { algorithm: options.algorithm } : {}),
      })
      .then((r) => r.data);
  },
};

/** 统一提取 NestJS / Python 的错误文案 */
export function errorText(err: unknown): string {
  if (typeof err === 'object' && err !== null) {
    const e = err as {
      response?: { status?: number; data?: { message?: unknown; detail?: unknown } };
      code?: string;
      message?: string;
    };
    const data = e.response?.data;
    if (data) {
      const raw = data.message ?? data.detail;
      if (typeof raw === 'string' && raw.trim()) return raw;
      if (Array.isArray(raw)) {
        return raw
          .map((item) => (typeof item === 'string' ? item : JSON.stringify(item)))
          .join('；');
      }
    }

    // 代理层拿不到后端时给的是纯文本 500（"Error occurred while trying to proxy"），
    // axios 只会抛 "Request failed with status code 500"，看不出问题在哪。
    const status = e.response?.status ?? 0;
    if (status === 500 || status === 502 || status === 503 || status === 504) {
      return `后端服务暂不可用（HTTP ${status}）：Node/Python 可能正在编译或重启，等几秒再试`;
    }
    if (e.code === 'ECONNABORTED') return '请求超时：后端处理太久，稍后重试或减小规划范围';
    if (e.code === 'ERR_NETWORK') return '连不上后端：确认 3000 / 8000 端口已启动';

    if (e.message) return e.message;
  }
  return '请求失败';
}
