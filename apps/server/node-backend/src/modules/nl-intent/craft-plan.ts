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

export interface GroupCount {
  /** 分组里点名的地名（原文原词） */
  place: string;
  /** 这个地点要点名派几架 */
  count: number;
}

/** 紧挨在「N 架」前面的派单动词：带它的那个「N 架」是**总机数**，不是某一组的架数 */
const DISPATCH_BEFORE = /(?:派|让|用|调|安排|出动|再派|另派|派出)\s*了?\s*$/;

/**
 * 「N 架去 X」：把**分组里点名的架数**抠出来。
 *
 * 模型经常把「五架去大昭寺，另外五架去八廓街」压成每个地点一个任务，10 架最后只派出
 * 2 架（实测同一句话 3 次解析里 2 次都是这样）。这里按原文补齐：每个「N 架」管到下一个
 * 「N 架」之前的地名；这一段里**只出现一个地名**且 N ≥ 2 时，认为这个地点要点名 N 架。
 *
 * 第一个「N 架」如果紧跟在「派/让/用」后面，它是总机数（「派十架无人机去 A、B」），
 * 不参与分组 —— 否则「派两架去大昭寺」会被展开成 2 个任务点。
 * 段里出现多个地名（「三架依次去 A、B、C」）也不展开，那是巡回而不是并行。
 */
export function groupCountsInText(text: string, places: string[]): GroupCount[] {
  const marks = [...text.matchAll(/(\d+|[零一二两三四五六七八九十]{1,3})\s*(?:架|台)/g)];
  const unique = [...new Set(places.filter((p) => p && p.length > 0))];
  if (marks.length === 0 || unique.length === 0) return [];

  const out: GroupCount[] = [];
  marks.forEach((mark, i) => {
    const index = mark.index ?? 0;
    if (i === 0 && DISPATCH_BEFORE.test(text.slice(Math.max(0, index - 6), index))) return;
    const count = parseCount(mark[1]);
    if (count === null || count < 2) return;

    const segment = text.slice(index + mark[0].length, marks[i + 1]?.index ?? text.length);
    const hit = unique.filter((p) => segment.includes(p));
    if (hit.length !== 1) return;

    // 同一地点被多个分组点到时**相加**（「五架去大昭寺，另外三架也去大昭寺」= 8 架），
    // 不是以最后一次为准 —— 用户两句都点名了，丢掉哪一句都是少派。
    const at = out.findIndex((g) => g.place === hit[0]);
    if (at >= 0) out[at] = { place: hit[0], count: out[at].count + count };
    else out.push({ place: hit[0], count });
  });
  return out;
}

/**
 * 原文里有没有「第 N 架 / 另一架 / 剩下那架」这类**逐架分组标记**。
 *
 * 有标记就说明用户是在按架分工（「一架去大昭寺，另一架也去大昭寺」），
 * 同一个地点出现多次是用户要的，不能当重复点收掉。
 */
export function hasCraftGrouping(text: string): boolean {
  return /第\s*([一二两三四五六七八九十]{1,3}|\d{1,3})\s*(?:架|台)|([一二两三四五六七八九十]|\d{1,3})\s*号\s*机|另\s*(?:外)?\s*一?\s*(?:架|台)|剩\s*下|其\s*余|余\s*下/.test(
    text,
  );
}

export interface PlaceQuota {
  /** 地名（原文原词） */
  place: string;
  /** 这个地点该有几个任务点；1 = 一架一趟 */
  count: number;
  /** 原文是否明确点名了这个地点的架数（否则按 1 对 1） */
  explicit: boolean;
}

/**
 * 每个地点**该有几个任务点** —— 校准的唯一依据，模型输出只做参考。
 *
 * 两条路都必须走，否则奇偶机数结果会不一样（实测同一句式）：
 *   - 「派五架去大昭寺、八廓街」模型自己拆成 5+5 共 10 个任务（2/4/6 架时不拆）→ 要**收敛**回 2 个
 *   - 「派十架…五架去大昭寺，另外五架去八廓街」模型压成 2 个任务 → 要**补齐**到 10 个
 *
 * 判定：
 *   ① 原文点名了某个地点的架数（`groupCountsInText`）→ 就按点名值；
 *   ② 整句只有**一个**地点、且只出现一次「N 架」且 N ≥ 2（「派三架无人机去大昭寺」）→
 *      N 架都去这个地点，没有歧义，按 N 个；
 *   ③ 其余（多地点又没说谁去哪）→ 1 对 1，每个地点 1 个任务点，交给分配器。
 */
export function placeQuotasInText(text: string, places: string[]): PlaceQuota[] {
  const unique = [...new Set(places.filter((p) => p && p.length > 0))];
  if (unique.length === 0) return [];
  // 用户在按架分工（「一架去 A，另一架去 B」）时不做任何校准：
  // 同一地点出现多次是用户要的，交给 splitCraftsByText / 模型给的 craft 处理。
  if (hasCraftGrouping(text)) return [];

  const groups = new Map(groupCountsInText(text, unique).map((g) => [g.place, g.count]));
  const marks = [...text.matchAll(/(\d+|[零一二两三四五六七八九十]{1,3})\s*(?:架|台)/g)];

  // 单地点特例只在「整句只有一个架数标记」时成立：
  // 「三架无人机待命，派最近的一架去大昭寺」有两个标记，实际只派 1 架，不能当成 3 架都去。
  const total = marks.length === 1 ? uavCountInText(text) : null;
  const single = unique.length === 1 && total !== null && total >= 2 ? total : null;

  return unique.map((place) => {
    const group = groups.get(place);
    if (group !== undefined) return { place, count: group, explicit: true };
    if (single !== null) return { place, count: single, explicit: true };
    return { place, count: 1, explicit: false };
  });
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
 * 同距时的兜底顺序：电量高的先派（同样的路它能飞更久），再按 id 保证结果可复现。
 * 只比 id 会让「所有机位重合 / 坐标缺失」的场景永远派 01、02、03。
 */
function preferUav(a: UavRow, b: UavRow): boolean {
  if (a.battery !== b.battery) return a.battery > b.battery;
  return a.id < b.id;
}

/**
 * 没分组、只点名机数时挑机：**按就近**，不是取离重心最近的那几架。
 *
 * 贪心覆盖：每轮选「能让还没被覆盖的任务点的最近距离和降得最多」的那架，
 * 相当于 k-median 的贪心解 —— 主城区的点会自然分给各自最近的机，
 * 而不是全挤在离重心最近的 01/02 上。返回顺序即挑选顺序（越有用越靠前）。
 */
export function pickFleetByCoverage(
  uavs: UavRow[],
  size: number,
  points: Array<{ x: number; y: number }>,
): UavRow[] {
  const limit = Math.max(1, Math.min(size, uavs.length));
  const free = [...uavs];
  const picked: UavRow[] = [];
  // 每个任务点当前最近的取机距离；Infinity = 还没被任何已选机覆盖
  const covered = points.map(() => Number.POSITIVE_INFINITY);

  while (picked.length < limit && free.length > 0) {
    let bestIdx = 0;
    let bestGain = -1;
    let bestSum = Number.POSITIVE_INFINITY;

    for (let i = 0; i < free.length; i += 1) {
      const cand = free[i];
      let gain = 0;
      let sum = 0;
      for (let j = 0; j < points.length; j += 1) {
        const d = planarDist(cand, points[j]);
        sum += d;
        if (covered[j] !== Number.POSITIVE_INFINITY) {
          gain += Math.max(0, covered[j] - d);
        }
      }
      if (i === 0) {
        bestIdx = 0;
        bestGain = gain;
        bestSum = sum;
        continue;
      }
      if (gain > bestGain + 1e-9) {
        bestIdx = i;
        bestGain = gain;
        bestSum = sum;
      } else if (gain > bestGain - 1e-9) {
        // 覆盖收益打平：先比到所有任务的距离和，再比电量/id
        const cur = free[bestIdx];
        const tieBetter =
          sum < bestSum - 1e-9 ||
          (Math.abs(sum - bestSum) <= 1e-9 && preferUav(cand, cur));
        if (tieBetter) {
          bestIdx = i;
          bestGain = Math.max(bestGain, gain);
          bestSum = sum;
        }
      }
    }

    const chosen = free.splice(bestIdx, 1)[0];
    picked.push(chosen);
    points.forEach((p, j) => {
      covered[j] = Math.min(covered[j], planarDist(chosen, p));
    });
  }

  return picked;
}

/** 载荷余量：与 Python `capability_mask` 的 payload_margin_ratio 保持一致 */
const PAYLOAD_MARGIN = 0.1;
/** 档位边界：可用载荷 / 任务载荷。改这里必须同步 `_common.py` 的 PAYLOAD_TIER_* */
const PAYLOAD_TIER_1 = 1.3;
const PAYLOAD_TIER_2 = 2.5;

/**
 * 同基站（所有机坐标重合）时的选机：**先看能不能到，再比档位与使用次数**。
 *
 * 排序三档，前一档分出胜负就不看后面：
 *   1. 能覆盖的任务点数（多者优先）——远点只有大电池机够得着，必须让它们先进候选池；
 *   2. 载荷档位（刚好够用优先，避免 8 kg 机送 1 kg 件）；
 *   3. 历史架次（轮转）与 id（确定性）。
 *
 * 为什么不能只按档位：用户不报载荷时所有机同档，会按 id 选出最小电池的三架，
 * 结果远点谁都去不了、能去的大电池机反而闲置。
 */
export function pickFleetByCapability(
  uavs: UavRow[],
  tasks: Array<{
    payload_weight?: number | null;
    position: { x: number; y: number };
    time_limit?: number | null;
  }>,
  size: number,
): UavRow[] {
  const limit = Math.max(1, Math.min(size, uavs.length));
  const totalPayload = tasks.reduce((sum, t) => sum + (t.payload_weight ?? 0), 0);
  const maxSortie = Math.max(1, ...uavs.map((u) => u.sortie_count ?? 0));

  /** 与 Python capability_mask 同口径：单任务单独往返是否可行 */
  const canReach = (uav: UavRow, task: (typeof tasks)[number]): boolean => {
    const roundTrip = 2 * Math.hypot(
      task.position.x - uav.position.x,
      task.position.y - uav.position.y,
    );
    if ((task.payload_weight ?? 0) > uav.max_payload * (1 - PAYLOAD_MARGIN)) return false;
    if (roundTrip * 0.1 + PAYLOAD_MARGIN * uav.battery > uav.battery) return false;
    if (task.time_limit && roundTrip / Math.max(uav.speed || 10, 1) > task.time_limit) return false;
    return true;
  };

  const coverage = (uav: UavRow): number =>
    tasks.reduce((n, task) => n + (canReach(uav, task) ? 1 : 0), 0);

  const score = (uav: UavRow): number => {
    const usable = uav.max_payload * (1 - PAYLOAD_MARGIN);
    const ratio = usable / Math.max(totalPayload, 1e-6);
    const tier = ratio <= PAYLOAD_TIER_1 ? 0 : ratio <= PAYLOAD_TIER_2 ? 1 : 2;
    return 0.7 * (tier / 2) + 0.3 * ((uav.sortie_count ?? 0) / maxSortie);
  };

  return [...uavs]
    .sort((a, b) => {
      const coverageDiff = coverage(b) - coverage(a);
      if (coverageDiff !== 0) return coverageDiff;       // 能到的点多者优先
      const scoreDiff = score(a) - score(b);
      if (Math.abs(scoreDiff) > 1e-9) return scoreDiff;  // 再比档位与使用次数
      return a.id.localeCompare(b.id);
    })
    .slice(0, limit);
}

/**
 * 矩形最小代价指派（行数 ≤ 列数）：返回每行选中的列号。
 * 用来把「第几架」整体分给无人机 —— 逐架贪心会让第一架先抢走第二架更近的机。
 */
function assignMinCost(cost: number[][]): number[] {
  const n = cost.length;
  const m = cost[0].length;
  const INF = Number.POSITIVE_INFINITY;
  const u = new Array<number>(n + 1).fill(0);
  const v = new Array<number>(m + 1).fill(0);
  const p = new Array<number>(m + 1).fill(0);
  const way = new Array<number>(m + 1).fill(0);

  for (let i = 1; i <= n; i += 1) {
    p[0] = i;
    let j0 = 0;
    const minv = new Array<number>(m + 1).fill(INF);
    const used = new Array<boolean>(m + 1).fill(false);
    do {
      used[j0] = true;
      const i0 = p[j0];
      let delta = INF;
      let j1 = 0;
      for (let j = 1; j <= m; j += 1) {
        if (used[j]) continue;
        const cur = cost[i0 - 1][j - 1] - u[i0] - v[j];
        if (cur < minv[j]) {
          minv[j] = cur;
          way[j] = j0;
        }
        if (minv[j] < delta) {
          delta = minv[j];
          j1 = j;
        }
      }
      for (let j = 0; j <= m; j += 1) {
        if (used[j]) {
          u[p[j]] += delta;
          v[j] -= delta;
        } else {
          minv[j] -= delta;
        }
      }
      j0 = j1;
    } while (p[j0] !== 0);
    do {
      const j1 = way[j0];
      p[j0] = p[j1];
      j0 = j1;
    } while (j0 !== 0);
  }

  const res = new Array<number>(n).fill(-1);
  for (let j = 1; j <= m; j += 1) {
    if (p[j] !== 0) res[p[j] - 1] = j - 1;
  }
  return res;
}

/**
 * 按机数裁剪机队：点名的架数 N 才是这次要动的机，库里其余 idle 机不参与。
 * 有分组时把「第几架」整体分给无人机，**总距离最小**（不是逐架贪心抢最近的）；
 * 同距先比电量，再按 id 保证可复现。剩下的槽位按到全局锚点的距离补齐。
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
      if (d < db - 1e-9 || (Math.abs(d - db) <= 1e-9 && preferUav(cand, best))) best = cand;
    }
    free.splice(free.indexOf(best), 1);
    return best;
  };

  const activeSlots = slots.slice(0, limit);
  if (activeSlots.length > 0) {
    // 同距兜底：电量高的排前、编号小的排前 —— 用远小于 1 m 的惩罚项塞进代价里
    const maxBattery = Math.max(...uavs.map((u) => u.battery), 1);
    const cost = activeSlots.map((slot) =>
      uavs.map(
        (uav) =>
          planarDist(uav, slot.anchor) +
          (maxBattery - uav.battery) * 1e-7 +
          uavs.indexOf(uav) * 1e-12,
      ),
    );
    const assign = assignMinCost(cost);
    activeSlots.forEach((slot, i) => {
      const uav = uavs[assign[i]];
      if (!uav) return;
      byCraft.set(slot.craft, uav);
      picked.push(uav);
      free.splice(free.indexOf(uav), 1);
    });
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
