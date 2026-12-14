// Node 后端 API 客户端 — 空域模型 / 航线规划 / 自然语言解析
//
// 前端不直接调 Python 的空域规划：Node 负责 PostGIS 取障碍圆、航点回填经纬度，
// 返回的 waypoint 自带 lon/lat，地图可以直接画。

import { createHttpClient } from '../http';
import type {
  AirspaceModel,
  AirspaceModelDetail,
  ClearanceResult,
  ParseClarifyPayload,
  ParseResult,
  PlanResult,
  PlanRouteResult,
} from '../types';

// 规划是同步重计算：8 km 航段单程 ~30 s，往返翻倍；给足 5 分钟，
// 宁可在界面上显示进度等，也不要因为排程长直接判失败
const http = createHttpClient('/api/v1', 300000);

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

  plan(params: PlanParams, signal?: AbortSignal) {
    return http.post<PlanResult>('/airspace/plan', params, { signal }).then((r) => r.data);
  },

  /** 一架机依次飞多个点（可选返航）—— 单机巡回的唯一正确入口 */
  planRoute(params: PlanRouteParams, signal?: AbortSignal) {
    return http.post<PlanRouteResult>('/airspace/plan-route', params, { signal }).then((r) => r.data);
  },

  /**
   * 自然语言 → 场景 + 任务列表。
   * locations 是用户在「补充任务点」弹框里确认过的坐标，按下标对应任务；
   * 传了就以它为准（覆盖地名库与模型给的坐标），并带上每个点的高度。
   */
  parseInstruction(
    instruction: string,
    options: {
      execute?: boolean;
      algorithm?: string;
      locations?: Array<{
        x: number;
        y: number;
        z?: number;
        name?: string;
        /** 用户在弹框里确认/改过的载荷（kg） */
        payload_weight?: number;
      }>;
      /** 用户点「取消」时中断这次解析 */
      signal?: AbortSignal;
    } = {},
  ) {
    return http
      .post<ParseResult>(
        '/nl/parse',
        {
          instruction,
          execute: options.execute ?? false,
          ...(options.algorithm ? { algorithm: options.algorithm } : {}),
          ...(options.locations && options.locations.length > 0
            ? { locations: options.locations }
            : {}),
        },
        { signal: options.signal },
      )
      .then((r) => r.data);
  },
};

/** 422「未识别到真实地名」的报文体；不是这种情况返回 null */
export function parseClarifyPayload(err: unknown): ParseClarifyPayload | null {
  const e = err as { response?: { status?: number; data?: Partial<ParseClarifyPayload> } };
  const data = e.response?.data;
  if (e.response?.status !== 422 || !data || !Array.isArray(data.tasks)) return null;
  return {
    message: data.message ?? '未识别到任务位置',
    unrecognized: data.unrecognized ?? [],
    suggestions: data.suggestions ?? [],
    tasks: data.tasks,
  };
}

/** 统一提取 NestJS / Python 的错误文案 */
export function errorText(err: unknown): string {
  if (typeof err === 'object' && err !== null) {
    const e = err as {
      response?: { status?: number; data?: { message?: unknown; detail?: unknown } };
      code?: string;
      message?: string;
    };
    const status = e.response?.status ?? 0;
    const data = e.response?.data;
    if (data) {
      const raw = data.message ?? data.detail;
      const text = typeof raw === 'string' ? raw.trim() : '';
      // Node 连不到 Python 时只会回 "fetch failed"，对用户没有意义，走下面的统一提示
      const upstreamDead =
        status >= 500 && /fetch failed|ECONNREFUSED|ECONNRESET|socket hang up|aborted/i.test(text);
      if (text && !upstreamDead) return text;
      if (Array.isArray(raw)) {
        return raw
          .map((item) => (typeof item === 'string' ? item : JSON.stringify(item)))
          .join('；');
      }
    }

    // 代理层拿不到后端时给的是纯文本 500（"Error occurred while trying to proxy"），
    // axios 只会抛 "Request failed with status code 500"，看不出问题在哪。
    if (status === 500 || status === 502 || status === 503 || status === 504) {
      return `后端服务暂不可用（HTTP ${status}）：Node/Python 可能正在编译或重启，等几秒再试`;
    }
    if (e.code === 'ECONNABORTED') return '请求超时：后端处理太久，稍后重试或减小规划范围';
    if (e.code === 'ERR_NETWORK') return '连不上后端：确认 3000 / 8000 端口已启动';

    if (e.message) return e.message;
  }
  return '请求失败';
}
