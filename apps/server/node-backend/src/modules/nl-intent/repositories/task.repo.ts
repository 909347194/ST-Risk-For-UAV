// 任务仓库 — 把 NL 解析出的任务写回 `tasks` 表
//
// 为什么写：`allocation_items.task_id` 之前只能指向 LLM 现编的 "task-1"，
// 库里没有这条记录，前端和历史查询都追不到任务本身。落库后同一个地名
// 重复解析会命中同一行（id 由「地名 + 坐标」哈希而来），不会越攒越多。
//
// 坐标口径：与 `uavs.position` 一致，存**局部米制**（算法坐标系），
// 尽管列声明是 SRID 4326 —— 全系统都在这个口径上，别单独改这一列。

import { Injectable, Logger } from '@nestjs/common';
import { pgClient } from '@/db/engine';

export interface TaskWrite {
  id: string;
  name: string;
  position: { x: number; y: number; z: number };
  priority: string;
  payload_weight: number;
  time_limit: number | null;
}

@Injectable()
export class TaskRepo {
  private readonly logger = new Logger(TaskRepo.name);

  /** 幂等写入：同 id 覆盖（重复解析同一地名不会产生新行） */
  async upsertMany(tasks: TaskWrite[]): Promise<number> {
    if (tasks.length === 0) return 0;
    const payload = JSON.stringify(
      tasks.map((t) => ({
        id: t.id,
        name: t.name,
        x: t.position.x,
        y: t.position.y,
        z: t.position.z,
        priority: t.priority,
        payload_weight: t.payload_weight,
        time_limit: t.time_limit,
      })),
    );
    try {
      const rows = (await pgClient`
        INSERT INTO tasks (id, name, position, priority, payload_weight, time_limit, status)
        SELECT t->>'id',
               t->>'name',
               ST_SetSRID(ST_MakePoint((t->>'x')::float8,
                                       (t->>'y')::float8,
                                       COALESCE((t->>'z')::float8, 0)), 4326),
               COALESCE(t->>'priority', 'medium'),
               COALESCE((t->>'payload_weight')::float8, 0),
               NULLIF(t->>'time_limit', '')::float8,
               'pending'
        FROM jsonb_array_elements(${payload}::jsonb) AS t
        ON CONFLICT (id) DO UPDATE
        SET name = EXCLUDED.name,
            position = EXCLUDED.position,
            priority = EXCLUDED.priority,
            payload_weight = EXCLUDED.payload_weight,
            time_limit = EXCLUDED.time_limit,
            updated_at = now()
        RETURNING id
      `) as unknown as { id: string }[];
      return rows.length;
    } catch (err) {
      // 落库失败不该打断解析结果返回 —— 只是任务不可追溯，记 warning 由上层拼进 warnings
      this.logger.warn(`tasks 落库失败: ${(err as Error).message}`);
      throw err;
    }
  }
}
