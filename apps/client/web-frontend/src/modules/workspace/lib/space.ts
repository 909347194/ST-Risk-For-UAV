// 对话工程落盘 API — 由 Vite 本地服务写入 <repo>/spaces/<hash>.uav
//
// 目录结构：
//   meta.json      工程元信息（id / title / 时间）
//   messages.json  对话内容
//   state.json     当前各项状态（机型、参数、最近结果）
//   events.jsonl   每次调用的成功 / 失败日志
//   routes/*.json  航线规划结果

import type { ChatMessage, SpaceEvent, SpaceMeta } from '@/api/types';

const BASE = '/__space';

async function json<T>(res: Response): Promise<T> {
  if (!res.ok) {
    const body = (await res.json().catch(() => null)) as { message?: string } | null;
    throw new Error(body?.message ?? `本地服务错误 ${res.status}`);
  }
  return (await res.json()) as T;
}

export interface SpaceLoaded {
  meta: SpaceMeta;
  messages: ChatMessage[];
  state: Record<string, unknown>;
  events: SpaceEvent[];
  routes: string[];
}

export const spaceApi = {
  async list(): Promise<SpaceMeta[]> {
    const res = await fetch(`${BASE}/list`);
    const data = await json<{ spaces: SpaceMeta[] }>(res);
    return data.spaces;
  },

  async create(title = '新工程'): Promise<SpaceMeta> {
    const res = await fetch(`${BASE}/create`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ title }),
    });
    const data = await json<{ meta: SpaceMeta }>(res);
    return data.meta;
  },

  async load(id: string): Promise<SpaceLoaded> {
    const res = await fetch(`${BASE}/load?id=${encodeURIComponent(id)}`);
    return json<SpaceLoaded>(res);
  },

  async save(id: string, file: string, content: unknown, append = false) {
    const body = typeof content === 'string' ? content : JSON.stringify(content);
    await fetch(`${BASE}/save`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ id, file, content: body, append }),
    });
  },

  async log(id: string, event: Omit<SpaceEvent, 'ts' | 'space'>) {
    const line = JSON.stringify({ ...event, space: id, ts: new Date().toISOString() }) + '\n';
    await this.save(id, 'events.jsonl', line, true);
  },

  /** 删除整个工程目录（meta / messages / state / routes 一起删） */
  async remove(id: string) {
    const res = await fetch(`${BASE}/delete`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ id }),
    });
    await json<{ ok: boolean }>(res);
  },
};
