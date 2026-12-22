// ORM 模型 — 任务表（PostGIS 几何列）

import type { SensorRatings } from '../../contracts/capabilities';
import { jsonb, pgTable, text, real, integer, geometry } from 'drizzle-orm/pg-core';

export const tasks = pgTable('tasks', {
  id: text('id').primaryKey(),
  requiredUavs: integer('required_uavs').notNull().default(1),
  allowedModels: text('allowed_models').array().notNull().default([]),
  requiredSensors: jsonb('required_sensors').$type<SensorRatings>().notNull().default({}),
  position: geometry('position', { type: 'point', srid: 4326 }).notNull(),
  priority: text('priority').notNull().default('medium'),
  payloadWeight: real('payload_weight').notNull(),
  timeLimit: integer('time_limit'),  // 秒，可选
  status: text('status').notNull().default('pending'),
});
