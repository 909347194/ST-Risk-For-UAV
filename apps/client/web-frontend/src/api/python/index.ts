// Python 后端 API 客户端 — 6 大业务模块
//
// 走 Vite 代理 /api/python → :8000/api/v1（见 vite.config.ts）。

import { createHttpClient } from '../http';
import type { AdaptabilityResult, AllocationResult, RiskAssessmentResult, SensorRatings, Uav } from '../types';

const http = createHttpClient('/api/python', 120000);

export interface TaskPayload {
  required_sensors?: SensorRatings;
  required_uavs?: number;
  allowed_models?: string[];
  id: string;
  position: { x: number; y: number; z: number };
  priority: string;
  payload_weight: number;
  time_limit: number | null;
}

export const pythonApi = {
  async health() {
    return (await http.get<{ status: string }>('/health')).data;
  },

  // ① 无人机资源
  async listUavs() {
    const { data } = await http.get<{ uavs: Uav[]; total: number }>('/uavs');
    return data;
  },
  async createUav(payload: {
    base_id?: string | null;
    sensors?: SensorRatings;
    airframe_model?: string | null;
    id: string;
    position: { x: number; y: number; z: number };
    speed: number;
    max_payload: number;
    battery: number;
  }) {
    const { data } = await http.post<{ uav: Uav }>('/uavs', payload);
    return data.uav;
  },
  async updateUavStatus(id: string, status: string) {
    const { data } = await http.patch<{ uav: Uav }>(`/uavs/${encodeURIComponent(id)}/status`, { status });
    return data.uav;
  },
  async deleteUav(id: string) {
    await http.delete(`/uavs/${encodeURIComponent(id)}`);
  },
  async uavSnapshot(id: string) {
    const { data } = await http.get(`/uavs/${encodeURIComponent(id)}/snapshot`);
    return data;
  },

  // ② 任务适配
  async evaluateAdaptability(payload: {
    uav_id?: string;
    uav?: Uav;
    task: TaskPayload;
    engine?: 'mpnn' | 'rule';
    min_battery_reserve?: number;
  }) {
    const { data } = await http.post<{ result: AdaptabilityResult }>('/adaptability/evaluate', payload);
    return data.result;
  },
  async batchAdaptability(payload: {
    uavs: Uav[];
    task: TaskPayload;
    engine?: 'mpnn' | 'rule';
    min_battery_reserve?: number;
  }) {
    const { data } = await http.post<{ engine: string; results: AdaptabilityResult[]; best_uav_id: string | null }>(
      '/adaptability/batch',
      payload,
    );
    return data;
  },

  // ③ 风险评估
  async assessRisk(payload: {
    uav: Uav;
    task: TaskPayload;
    obstacles?: Array<{ center: { x: number; y: number; z: number }; radius: number }>;
    weather_factor?: number;
  }) {
    const { data } = await http.post<RiskAssessmentResult>('/risk/assess', payload);
    return data;
  },

  // ④ 任务分配
  async allocate(
    payload: {
      uavs: Uav[];
      tasks: TaskPayload[];
      algorithm?: string;
      params?: Record<string, unknown> | null;
      stations?: Array<{ id: string; position: { x: number; y: number; z: number }; power: number; slots: number }>;
      sigma?: number;
      energy_strategy?: string;
      /** 点名的每架机都必须出一趟（cw/de 会把多点串给同机、让其它机闲置） */
      require_all_uavs?: boolean;
    },
    signal?: AbortSignal,
  ) {
    const { data } = await http.post<AllocationResult>('/tasks/allocate', payload, { signal });
    return data;
  },
  async listAllocationAlgorithms() {
    const { data } = await http.get<Array<{ name: string; description: string }>>('/tasks/algorithms');
    return data;
  },

  // ⑤ 航线规划（前端默认走 Node /airspace/plan，这里保留直连能力）
  async listPathAlgorithms() {
    const { data } = await http.get<Array<{ name: string; description: string }>>('/paths/algorithms');
    return data;
  },

  // ⑥ 飞行监控
  async monitoringOverview() {
    const { data } = await http.get<{ active_uavs: number }>('/monitoring/overview');
    return data;
  },
  async track(uavId: string, limit = 100) {
    const { data } = await http.get(`/monitoring/track/${encodeURIComponent(uavId)}`, { params: { limit } });
    return data;
  },
  async alerts(uavId: string) {
    const { data } = await http.get(`/monitoring/alerts/${encodeURIComponent(uavId)}`);
    return data as { uav_id: string; alerts: string[] };
  },
  async submitSnapshot(payload: {
    uav_id: string;
    x: number;
    y: number;
    z?: number;
    battery_remaining: number;
    speed: number;
    heading: number;
    timestamp: number;
  }) {
    const { data } = await http.post('/monitoring/snapshot', payload);
    return data as { has_anomaly: boolean; alerts: string[] };
  },
};
