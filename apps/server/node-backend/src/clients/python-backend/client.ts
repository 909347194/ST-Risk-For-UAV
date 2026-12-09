// Python 后端 HTTP 客户端 — 封装对 Python FastAPI 服务的调用

import { Injectable } from '@nestjs/common';

/** 把 FastAPI 的错误详情带出来 —— 只报 statusText 会丢掉「为什么 422」 */
async function describeError(res: Response): Promise<string> {
  let detail = res.statusText;
  try {
    const raw = await res.text();
    if (raw) {
      const body = JSON.parse(raw) as { detail?: unknown };
      detail = typeof body.detail === 'string' ? body.detail : raw.slice(0, 400);
    }
  } catch {
    /* 非 JSON 响应：保留 statusText */
  }
  return `Python backend ${res.status}: ${detail}`;
}

interface HttpClientOptions {
  baseUrl?: string;
  timeout?: number;
}

@Injectable()
export class PythonBackendClient {
  private readonly baseUrl: string;
  private readonly timeout: number;

  constructor(options: HttpClientOptions = {}) {
    this.baseUrl = options.baseUrl || process.env.PYTHON_BACKEND_URL || 'http://localhost:8000';
    this.timeout = options.timeout || 10000;
  }

  /** 通用 GET */
  async get<T>(path: string, timeoutMs?: number): Promise<T> {
    const res = await fetch(`${this.baseUrl}${path}`, {
      signal: AbortSignal.timeout(timeoutMs ?? this.timeout),
    });
    if (!res.ok) throw new Error(await describeError(res));
    return res.json() as Promise<T>;
  }

  /** 通用 POST */
  async post<T>(path: string, body: unknown, timeoutMs?: number): Promise<T> {
    const res = await fetch(`${this.baseUrl}${path}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
      signal: AbortSignal.timeout(timeoutMs ?? this.timeout),
    });
    if (!res.ok) throw new Error(await describeError(res));
    return res.json() as Promise<T>;
  }

  // ── 业务快捷方法 ──

  /** 航线规划（带空域障碍物时单次可跑到数十秒，8 km 约 30 s、13 km 约 60 s） */
  async planPath(params: Record<string, unknown>, timeoutMs = 300000) {
    return this.post('/api/v1/paths/plan', params, timeoutMs);
  }

  /** 任务分配（de/cw 在任务多时可跑数秒，超时放宽） */
  async allocateTasks(params: Record<string, unknown>, timeoutMs = 60000) {
    return this.post('/api/v1/tasks/allocate', params, timeoutMs);
  }

  /** 风险评估 */
  async assessRisk(params: Record<string, unknown>) {
    return this.post('/api/v1/risk/assess', params);
  }

  /** 适配评估 */
  async evaluateAdaptability(params: Record<string, unknown>) {
    return this.post('/api/v1/adaptability/evaluate', params);
  }
}
