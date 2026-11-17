// Drizzle ORM — PostgreSQL + PostGIS + pgvector

import { drizzle } from 'drizzle-orm/postgres-js';
// postgres 是 CJS 包（module.exports = 函数）；allowSyntheticDefaultImports 只影响
// 类型检查，运行时仍编译成 `postgres_1.default` 而拿到 undefined。用 import=require。
// eslint-disable-next-line @typescript-eslint/no-require-imports
import postgres = require('postgres');
import * as schema from './models';

const DATABASE_URL = process.env.DATABASE_URL || 'postgresql://postgres:postgres@localhost:5432/st_risk';

const client = postgres(DATABASE_URL);
export const db = drizzle(client, { schema });
// 原生 postgres.js 客户端：PostGIS 查询（ST_Transform / 空域函数）走它，
// drizzle 的 schema 里没有这些表和函数。
export const pgClient = client;
