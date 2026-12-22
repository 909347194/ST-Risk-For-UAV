// ORM 模型 — UAV 表（PostGIS 几何列）

import type { SensorRatings } from '../../contracts/capabilities';
import { jsonb, pgTable, text, real, geometry } from 'drizzle-orm/pg-core';

import { bases } from './bases';

export const uavs = pgTable('uavs', {
  id: text('id').primaryKey(),
  airframeModel: text('airframe_model'),
  sensors: jsonb('sensors').$type<SensorRatings>().notNull().default({}),
  position: geometry('position', { type: 'point', srid: 4326 }).notNull(),
  speed: real('speed').notNull(),
  maxPayload: real('max_payload').notNull(),
  battery: real('battery').notNull(),
  status: text('status').notNull().default('idle'),
  /** 所属基站；null = 使用机队默认基站（单基站场景下等价） */
  baseId: text('base_id').references(() => bases.id),
});
