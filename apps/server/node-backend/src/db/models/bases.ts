// ORM 模型 — 基站表（无人机统一派出点）
//
// 表由 Alembic 迁移 b1a4c9d2f307 创建。**Drizzle 只做类型与查询，不生成迁移**：
// 再加一份 drizzle 迁移会和 Alembic 抢建表权。以后新增表一律先改 Alembic，
// 再补这里的 schema 定义。
//
// 坐标口径与 uavs.position 一致：列类型是 geometry(PointZ,4326)，存的却是
// **局部米制**数值（原点 = 空域模型 origin 的 EPSG:32646 平移），不是经纬度。

import { pgTable, text, geometry, timestamp } from 'drizzle-orm/pg-core';

export const bases = pgTable('bases', {
  id: text('id').primaryKey(),
  name: text('name').notNull(),
  position: geometry('position', { type: 'point', srid: 4326 }).notNull(),
  createdAt: timestamp('created_at', { withTimezone: true }).notNull().defaultNow(),
});
