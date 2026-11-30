// 多机编队精确指派 — 纯函数，不碰 IO
//
// 用户一句话里可能同时说「几架」和「每架飞哪些点」：
//   派两架无人机，一架依次巡航大昭寺、八廓街、罗布林卡，另一架飞到仙足岛。
// 识别出机数 + 每架的点位分组后必须做两件事，否则用户会看到「派了四架」：
//   ① 只把 N 架机交给分配器（库里 4 架 idle 不能全派）
//   ② 按用户说的分组锁定 uav → 任务，不再让 CW/匈牙利重新分车
//
// 这里只做「算」：读库、拼报文、告警文案都在 NlIntentService。

import type { UavRow } from './repositories/resource.repo';

const CN_DIGIT: Record<string, number> = {
  零: 0, 一: 1, 二: 2, 两: 2, 三: 3, 四: 4, 五: 5, 六: 6, 七: 7, 八: 8, 九: 9,
};

/** 与 Python 分配器保持一致的优先级权重（distance × weight = 代价） */
const PRIORITY_WEIGHT: Record<string, number> = {
  low: 1.0,
  medium: 1.5,
  high: 2.0,
  urgent: 3.0,
};

/** 中文数字（1–99）或阿拉伯数字 → number；解析不出返回 null */
export function parseCount(raw: string): number | null {
  if (/^\d+$/.test(raw)) return Number(raw);
  if (raw === '十') return 10;
  const m = raw.match(/^([一二两三四五六七八九])?十([一二三四五六七八九])?$/);
  if (m) return (m[1] ? CN_DIGIT[m[1]] : 1) * 10 + (m[2] ? CN_DIGIT[m[2]] : 0);
  if (raw.length === 1 && raw in CN_DIGIT) return CN_DIGIT[raw];
  return null;
}

/**
 * 从自然语言里抠「N 架 / N 台」的机数。
 *
 * 一句里可能出现多个「N 架」（「派两架，一架去 A，另一架去 B」），
 * 这里取**第一个**：它是用户给的总机数；后面的「一架」是在分组里描述。
 */
export function uavCountInText(text: string): number | null {
  const m = text.match(/(\d+|[零一二两三四五六七八九十]{1,3})\s*(?:架|台)/);
  return m ? parseCount(m[1]) : null;
}

/** craft 序号归一：只接受 ≥1 的整数，其余（0/负数/小数/NaN）当没说 */
export function normalizeCraft(raw: unknown): number | null {
  if (typeof raw !== 'number' || !Number.isFinite(raw)) return null;
  if (!Number.isInteger(raw) || raw < 1) return null;
  return raw;
}

/**
 * 模型没给 craft 时的规则兜底：按「第 N 架 / 另一架 / 剩下那架」这类分组标记，
 * 用**地名在原文里的位置**切分任务。
 *
 * 只在能切出 ≥2 架时才返回；否则返回 null（交给分配器）。
 * 例：「…一架依次巡航 A、B、C，另一架飞到 D」→ [1,1,1,2]
 */
export function splitCraftsByText(text: string, places: string[]): number[] | null {
  if (places.length < 2) return null;

  const marks: Array<{ pos: number; craft: number }> = [];
  const re =
    /第\s*([一二两三四五六七八九十]{1,3}|\d{1,3})\s*(?:架|台)|([一二两三四五六七八九十]|\d{1,3})\s*号\s*机|另\s*(?:外)?\s*一?\s*(?:架|台)|剩\s*下|其\s*余|余\s*下/g;
  let auto = 1;
  for (const m of text.matchAll(re)) {
    const explicit = parseCount(m[1] ?? m[2] ?? '');
    // 「另一架 / 剩下的」= 上一架 +1；「第 N 架 / N 号机」直接指定
    auto = explicit ?? auto + 1;
    marks.push({ pos: m.index ?? 0, craft: auto });
  }
  if (marks.length === 0) return null;

  const at = places.map((p) => text.indexOf(p));
  if (at.some((i) => i < 0)) return null;

  const crafts = at.map((pos) => {
    let craft = 1;
    for (const mk of marks) {
      if (mk.pos < pos) craft = Math.max(craft, mk.craft);
    }
    return craft;
  });
  return new Set(crafts).size >= 2 ? crafts : null;
}

export interface CraftSlot {
  /** 1 起的架号 */
  craft: number;
  /** 这一架的第一个任务点，用来挑离得最近的机 */
  anchor: { x: number; y: number };
}

export interface FleetPick {
  /** 实际参与本次任务的无人机（最多 size 架） */
  picked: UavRow[];
  /** 架号 → 无人机；没分组时为空 */
  byCraft: Map<number, UavRow>;
}

function planarDist(uav: UavRow, p: { x: number; y: number }): number {
  return Math.hypot(uav.position.x - p.x, uav.position.y - p.y);
}

/**
 * 按机数裁剪机队：点名的架数 N 才是这次要动的机，库里其余 idle 机不参与。
 * 有分组时逐架挑「离该架第一个点最近」的机（同距按 id 排，结果可复现），
 * 剩下的槽位再按到全局锚点的距离补齐。
 */
export function pickFleet(
  uavs: UavRow[],
  size: number,
  slots: CraftSlot[],
  anchor: { x: number; y: number },
): FleetPick {
  const limit = Math.max(1, Math.min(size, uavs.length));
  const free = [...uavs];
  const picked: UavRow[] = [];
  const byCraft = new Map<number, UavRow>();

  const takeNearest = (target: { x: number; y: number }): UavRow | null => {
    if (free.length === 0) return null;
    let best = free[0];
    for (const cand of free) {
      const d = planarDist(cand, target);
      const db = planarDist(best, target);
      if (d < db || (d === db && cand.id < best.id)) best = cand;
    }
    free.splice(free.indexOf(best), 1);
    return best;
  };

  for (const slot of slots) {
    if (picked.length >= limit) break;
    const chosen = takeNearest(slot.anchor);
    if (!chosen) break;
    byCraft.set(slot.craft, chosen);
    picked.push(chosen);
  }

  while (picked.length < limit) {
    const chosen = takeNearest(anchor);
    if (!chosen) break;
    picked.push(chosen);
  }

  return { picked, byCraft };
}

/** 锁定指派的单条代价：欧氏距离 × 优先级权重（与 Python hungarian 口径一致） */
export function pairCost(
  uav: UavRow,
  task: { position: { x: number; y: number; z: number }; priority: string },
): number {
  const d = Math.sqrt(
    (uav.position.x - task.position.x) ** 2 +
      (uav.position.y - task.position.y) ** 2 +
      (uav.position.z - task.position.z) ** 2,
  );
  return d * (PRIORITY_WEIGHT[task.priority] ?? 1.0);
}
