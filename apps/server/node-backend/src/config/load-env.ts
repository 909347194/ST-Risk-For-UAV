// 极简 .env 加载器 —— 零依赖，必须在其他模块之前 import
//
// 为什么不用 dotenv：Node 后端只读 5 个变量，而 dotenv 不是直接依赖
// （只作为 nest CLI 的传递依赖存在），独立部署后会消失。
// 为什么放在最前面：`@/db/engine` 在模块加载时就读取 DATABASE_URL，
// 若在 bootstrap() 里才加载 .env 已经晚了一步。

import { existsSync, readFileSync } from 'fs';
import { resolve } from 'path';

/** 从 cwd 依次向上找 .env：包目录 → apps/server → 仓库根 */
const CANDIDATES = [
  resolve(process.cwd(), '.env'),
  resolve(process.cwd(), '../../.env'),
  resolve(process.cwd(), '../../../.env'),
];

function loadEnv(): void {
  for (const file of CANDIDATES) {
    if (!existsSync(file)) continue;
    const text = readFileSync(file, 'utf8');
    for (const rawLine of text.split(/\r?\n/)) {
      const line = rawLine.trim();
      if (!line || line.startsWith('#')) continue;
      const eq = line.indexOf('=');
      if (eq <= 0) continue;
      const key = line.slice(0, eq).trim();
      let value = line.slice(eq + 1).trim();
      if (
        (value.startsWith('"') && value.endsWith('"')) ||
        (value.startsWith("'") && value.endsWith("'"))
      ) {
        value = value.slice(1, -1);
      }
      // 已存在的环境变量优先（与 pydantic-settings / docker 的语义一致）
      if (process.env[key] === undefined) process.env[key] = value;
    }
    return;
  }
}

loadEnv();
