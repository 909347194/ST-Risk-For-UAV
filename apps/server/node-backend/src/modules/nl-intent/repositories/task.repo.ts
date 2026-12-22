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

import type { Requirements } from '../dto/parse-request.dto';

export interface TaskWrite extends Requirements {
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

  /**
   * 幂等写入：同 id 覆盖（重复解析同一地名不会产生新行）
   *
   * 上游已保证同批 id 唯一（见 service 的 `nextTaskId`），但这里仍做去重兜底：
   * `INSERT ... ON CONFLICT (id) DO UPDATE` 遇到**同批重复主键**会整条语句报错
   * （"ON CONFLICT DO UPDATE command cannot affect row a second time"），
   * 结果是一条都写不进去 —— 比少写一条严重得多。
   * 去重后返回实际写入条数，上层据此提示「落库 n/m 条」。
   */
  async upsertMany(tasks: TaskWrite[]): Promise<number> {
    if (tasks.length === 0) return 0;

    // 同批按 id 去重，保留**最后**一条（与 upsert 覆盖语义一致：后写的赢）
    const deduped = new Map<string, TaskWrite>();
    for (const t of tasks) deduped.set(t.id, t);
    const rowsToWrite = [...deduped.values()];
    if (rowsToWrite.length < tasks.length) {
      this.logger.warn(
        `tasks 同批出现重复 id：收到 ${tasks.length} 条，去重后 ${rowsToWrite.length} 条`,
      );
    }

    const payload = JSON.stringify(
      rowsToWrite.map((t) => ({
        id: t.id,
        name: t.name,
        x: t.position.x,
        y: t.position.y,
        z: t.position.z,
        required_uavs: t.required_uavs ?? 1,
        allowed_models: t.allowed_models ?? [],
        required_sensors: t.required_sensors ?? {},
        priority: t.priority,
        payload_weight: t.payload_weight,
        time_limit: t.time_limit,
      })),
    );
    try {
      const rows = (await pgClient`
        INSERT INTO tasks (id, name, position, priority, payload_weight, time_limit, required_uavs, allowed_models, required_sensors, status)
        SELECT t->>'id',
               t->>'name',
               ST_SetSRID(ST_MakePoint((t->>'x')::float8,
                                       (t->>'y')::float8,
                                       COALESCE((t->>'z')::float8, 0)), 4326),
               COALESCE(t->>'priority', 'medium'),
               COALESCE((t->>'payload_weight')::float8, 0),
               NULLIF(t->>'time_limit', '')::float8,
               (t->>'required_uavs')::integer,
               ARRAY(SELECT jsonb_array_elements_text(t->'allowed_models')),
               t->'required_sensors',
               'pending'
        FROM jsonb_array_elements(${payload}::jsonb) AS t
        ON CONFLICT (id) DO UPDATE
        SET name = EXCLUDED.name,
            position = EXCLUDED.position,
            priority = EXCLUDED.priority,
            payload_weight = EXCLUDED.payload_weight,
            time_limit = EXCLUDED.time_limit,
            required_uavs = EXCLUDED.required_uavs,
            allowed_models = EXCLUDED.allowed_models,
            required_sensors = EXCLUDED.required_sensors,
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
