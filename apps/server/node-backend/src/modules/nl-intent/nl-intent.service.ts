// NL Intent Service — 编排：自然语言 → LLM 结构化解析 → 组装 Python /tasks/allocate 报文
//
// 分工：
//   LLM   只负责「理解」（scenario + tasks + 字段证据）
//   Service 负责「拼装」（读库取 uavs/stations、推导算法、坐标兜底、诊断信息）
//   Python 只负责「求解」（分配 + 可选充电规划）
//
// 这样换后端契约时只改本文件，不用重新调 prompt。

import { Injectable, Logger } from '@nestjs/common';
import { equipmentFleet, placeEquipment, readEquipment, supports } from './equipment';
import { requirements, type Requirements } from './dto/parse-request.dto';
import { createHash } from 'node:crypto';
import { PythonBackendClient } from '@/clients';
import { PiAiFactory } from './llm/pi-ai.factory';
import { getEmitPlanTool } from './llm/scenario.tool';
import { NL_INTENT_GROUP_PROMPT, NL_INTENT_SYSTEM_PROMPT } from './llm/prompt';
import {
  ResourceRepo,
  type StationRow,
  type UavRow,
} from './repositories/resource.repo';
import { PoiRepo, corePlace, normPlace, type PoiHit } from './repositories/poi.repo';
import { TaskRepo } from './repositories/task.repo';
import {
  normalizeCraft,
  pairCost,
  pickFleet,
  pickFleetByCapability,
  pickFleetByCoverage,
  placeQuotasInText,
  splitCraftsByText,
  uavCountInText,
} from './craft-plan';

export { uavCountInText } from './craft-plan';

// ── LLM 工具输出形状（emit_plan 的 arguments）──────────────────

export interface ScenarioOut {
  access_mode: 'single' | 'multi' | null;
  return_mode: 'open' | 'depot' | 'nest' | null;
  cooperative: boolean | null;
  has_dependencies: boolean | null;
  time_windows: boolean | null;
  priority_mix: boolean | null;
  heterogeneous: boolean | null;
  charging: boolean | null;
  time_budget_ms: number | null;
  /** 飞行高度 AGL（米）：用户说「80 米高」才填，没说则 null 交给前端问 */
  flight_altitude_m: number | null;
}

interface LlmTaskOut extends Requirements {
  name: string;
  /** 用户嘴里说的地名（"色拉寺""八廓街"），坐标只能由它查库得到 */
  place_name?: string;
  /** 这个点由第几架机负责（1 起）；用户没说谁飞哪个点则为空 */
  craft?: number | null;
  priority?: 'low' | 'medium' | 'high' | 'urgent';
  payload_weight_kg?: number;
  time_limit_sec?: number;
  x?: number;
  y?: number;
  z?: number;
}

interface EmitPlanArgs {
  scenario: ScenarioOut;
  /** 用户点名的机数（"两架"→2）；没说为 null */
  uav_count?: number | null;
  tasks: LlmTaskOut[];
  field_evidence?: Record<string, string[]>;
  unsupported_reason?: string;
}

// ── 对外返回形状 ──────────────────────────────────────────────

/** 可直接 POST 给 Python /api/v1/tasks/allocate 的报文 */
export interface AllocateRequestOut {
  uavs: UavRow[];
  tasks: Array<Requirements & {
    id: string;
    position: { x: number; y: number; z: number };
    priority: string;
    payload_weight: number;
    time_limit: number | null;
  }>;
  stations: StationRow[];
  algorithm: string;
  params: Record<string, unknown> | null;
  require_all_uavs?: boolean;
  energy_strategy: string;
}

export interface ParsedTask extends Requirements {
  id: string;
  name: string;
  /** 用户说的地名（LLM 原样），没提到则为 null */
  place: string | null;
  /** 这个点由第几架机负责（1 起）；用户没说则为 null */
  craft: number | null;
  /** 命中 POI 库的结果；没命中（或用户直接给了坐标）为 null */
  poi: PoiHit | null;
  position: { x: number; y: number; z: number };
  priority: string;
  payload_weight: number;
  time_limit: number | null;
  /** 坐标来源：poi=查地名库；request=LLM 原句给了坐标；caller=用户确认/前端注入；none=占位 */
  positionSource: 'poi' | 'llm' | 'caller' | 'none';
  /** 没拿到真实坐标，位置是 (0,0) 占位 —— 分配代价不可信 */
  coordinateMissing: boolean;
}

/** 一架机的编队任务：用户点名「这架飞这几个点」时的锁定结果 */
export interface CraftAssignment {
  /** 架号，1 起，对应原文里的「第一架/另一架」 */
  index: number;
  uavId: string;
  /** tour=依次飞多点；single=只去一个点 */
  mode: 'tour' | 'single';
  /** 飞完最后一点是否返航 */
  returnHome: boolean;
  tasks: Array<{
    id: string;
    name: string;
    place: string | null;
    position: { x: number; y: number; z: number };
    /** 锁定指派下这架的代价（距离 × 优先级权重），与分配器口径一致 */
    cost: number;
  }>;
}

/**
 * 422 时带回去的「任务点清单」：前端据此弹框，让用户逐点补位置与高度。
 * 已落地的点也一并返回，前端按下标回传 locations 时才能对齐。
 */
export interface ClarifyTaskInfo extends Requirements {
  /** 在 tasks 里的下标（0 起），locations 按它对齐 */
  index: number;
  name: string;
  place: string | null;
  /** 命中的 POI 经纬度；没命中为 null（前端用 x/y 自行换算） */
  lon: number | null;
  lat: number | null;
  /** 局部米制坐标 */
  x: number;
  y: number;
  z: number;
  /** 地名没命中时的候选，供弹框提示「你是想说」 */
  suggestions: string[];
  /** 位置是否已确定 */
  resolved: boolean;
  /** 模型解析出的载荷（kg）；弹框据此回显，用户可改 */
  payload_weight: number;
}

export interface ParseResult {
  instruction: string;
  model: string;
  /** LLM 对场景的解读（原样，供前端展示"它理解成了什么"） */
  scenario: ScenarioOut;
  /** 逐任务的中间产物（带 name，便于前端展示；name 不进 Python 报文） */
  tasks: ParsedTask[];
  /** 可以直接 POST /api/v1/tasks/allocate 的报文 */
  request: AllocateRequestOut;
  /** 每个已识别字段的取值 + 原文证据 */
  fields: Record<string, { value: unknown; evidence: string[] }>;
  unsupported: boolean;
  unsupportedReason: string | null;
  warnings: string[];
  /** 自然语言里提到的机数（"一架"→1）；没说则为 null */
  uavCount: number | null;
  /** 本次实际参与的机数（已按点名数量裁剪；没说机数时为库中 idle 全量） */
  fleetSize: number;
  /**
   * 用户点名「哪架飞哪些点」时的精确指派，按架号升序。
   * 非空即表示**不要把这批任务交给分配器重新分车**。
   */
  crafts: CraftAssignment[];
  /** 每个任务都归到了某一架（crafts 覆盖全部任务） */
  preciseAssignment: boolean;
  /**
   * 单机多目标巡回：一句话里说「一架 / 同一架」且给了 ≥2 个任务点。
   * 这种场景不该丢给分配器分车（会被拆成 2~N 架），而应由一架机依次飞完。
   */
  singleCraftTour: boolean;
  /** 巡回结束后是否补返航段（用户说"不用回来"时为 false） */
  returnHome: boolean;
  /** 本次解析是否降级成规则兜底（LLM 没吐 emit_plan） */
  degraded: boolean;
  /** 自然语言里识别到的飞行高度（米）；没说则为 null，前端会弹框问 */
  altitude: number | null;
  /** execute=true 时附上 Python 分配结果 */
  allocation?: unknown;
}

/** scenario 里非算法维度，只是描述，进不了 Python 报文 */
const ALGORITHM_BY_MODE: Record<string, string> = {
  single: 'mpnn_hungarian',
  multi: 'mpnn_multi',
};

/** 模型给的机数兜底归一：只接受 ≥1 的整数，其余当没说 */
function normalizeCount(raw: unknown): number | null {
  if (typeof raw !== 'number' || !Number.isFinite(raw)) return null;
  if (!Number.isInteger(raw) || raw < 1) return null;
  return raw;
}

@Injectable()
export class NlIntentService {
  private readonly logger = new Logger(NlIntentService.name);

  constructor(
    private readonly piFactory: PiAiFactory,
    private readonly resourceRepo: ResourceRepo,
    private readonly poiRepo: PoiRepo,
    private readonly taskRepo: TaskRepo,
    private readonly pythonClient: PythonBackendClient,
  ) {}

  async parse(
    instruction: string,
    options: {
      execute?: boolean;
      algorithm?: string;
      /** 用户在补点弹框里确认过的坐标（局部米制），按下标对应 tasks */
      locations?: Array<Requirements & {
        x: number;
        y: number;
        z?: number;
        name?: string;
        /** 用户在弹框里确认/改过的载荷（kg）；给了就覆盖模型解析值 */
        payload_weight?: number;
      }>;
    } = {},
  ): Promise<ParseResult> {
    const warnings: string[] = [];

    // ── 1. LLM 理解（失败时规则兜底，保证一句话不会整单报错）────────
    const llm = await this.callLlm(instruction);
    const args = llm.args;
    if (llm.degraded) {
      warnings.push('模型没有返回 emit_plan（回复为空或格式不对），本次用地名库规则兜底解析');
    }

    // ── 2. 不支持维度（先判前置，不污染后续）────────────────
    let unsupportedReason: string | null = args.unsupported_reason ?? null;
    if (args.scenario.cooperative === true && !unsupportedReason) {
      unsupportedReason = '多机协同打击（多机打同一目标）当前求解器不支持';
    }
    if (args.scenario.has_dependencies === true && !unsupportedReason) {
      unsupportedReason = '任务间前置依赖当前求解器不支持';
    }
    const unsupported = Boolean(unsupportedReason);

    if (args.scenario.time_budget_ms != null && (args.scenario.time_budget_ms ?? 0) <= 0) {
      warnings.push(`time_budget_ms=${args.scenario.time_budget_ms} 非正，已置 null`);
      args.scenario.time_budget_ms = null;
    }
    if (args.scenario.time_budget_ms != null) {
      warnings.push(
        `time_budget_ms=${args.scenario.time_budget_ms} 仅作场景描述：Python /tasks/allocate 不支持求解时限，已忽略`,
      );
    }
    if (args.scenario.return_mode && args.scenario.return_mode !== 'open') {
      warnings.push(
        `return_mode=${args.scenario.return_mode} MPNN 已预留返航电量，具体返航段需由 /airspace/plan-route 的 returnToStart 补`,
      );
    }
    if (args.scenario.time_windows === true) {
      warnings.push('time_windows=true：仅任务级 time_limit 生效，窗口需由任务 time_limit 表达');
    }
    // 高度：规划器的真高带是 10–120 m，越界不在这里拦（前端会夹），但要让调用方知道
    const rawAlt = args.scenario.flight_altitude_m;
    let altitude: number | null = null;
    if (rawAlt !== null && rawAlt !== undefined) {
      if (!Number.isFinite(rawAlt) || rawAlt <= 0) {
        warnings.push(`flight_altitude_m=${rawAlt} 非法，已置 null`);
      } else {
        altitude = rawAlt;
        if (rawAlt < 10 || rawAlt > 120) {
          warnings.push(`飞行高度 ${rawAlt} m 超出规划真高带 10–120 m，前端会夹到边界`);
        }
      }
    }

    // ── 3. 读资源池 ─────────────────────────────────────────
    const [uavs, stations] = await Promise.all([
      this.resourceRepo.findCandidateUavs(),
      this.resourceRepo.findStations(),
    ]);
    if (uavs.length === 0) {
      warnings.push('数据库中无 idle 状态的无人机，request.uavs 为空（Python 会返回 422）');
    }
    if (args.scenario.charging === true && stations.length === 0) {
      warnings.push('自然语言提到充电/换电，但库中无充电站，已按 stations 为空处理');
    }

    // ── 4. 任务落地：地名 → POI 库 → 坐标 ────────────────────
    // 坐标来源优先级：① 用户在弹框里确认过的 locations（人给的最可信）
    //                 ② LLM 原句明确报出的坐标  ③ POI 地名库
    // 三者都没有 → 422「未识别到真实地名」，把整张任务点清单带回去让前端弹框补点，
    // 不再静默置 (0,0) 造一个假分配。
    const injected = options.locations ?? [];
    const rawTasks = args.tasks ?? [];
    const poiMap = await this.poiRepo.resolve(rawTasks.map((t) => t.place_name ?? ''));

    const tasks: ParsedTask[] = [];
    const unresolved: Array<{ index: number; place: string; suggestions: string[] }> = [];
    /** 本批已用过的 task id → 出现次数；同地点多次出现时靠它派生 `-2`/`-3` 后缀 */
    const usedIds = new Map<string, number>();

    // 行数取两者最大值：弹框里补出来的点可能比 LLM 识别到的任务还多
    // （「三个点」这种没名没坐标的话，模型给不出任务，全靠用户点图）
    const total = Math.max(rawTasks.length, injected.length);

    for (let i = 0; i < total; i += 1) {
      const t: LlmTaskOut = rawTasks[i] ?? { name: '' };
      const fromLlm = t.x !== undefined && t.y !== undefined;
      const key = normPlace(corePlace(t.place_name));
      const poi = key ? (poiMap.get(key) ?? null) : null;
      const caller = injected[i];
      const fallback = total === 1 ? readEquipment(instruction) : {};
      const parsed = requirements.safeParse({
        required_uavs: caller?.required_uavs ?? t.required_uavs,
        allowed_models: caller?.allowed_models ?? t.allowed_models ?? fallback.allowed_models,
        required_sensors: caller?.required_sensors ?? t.required_sensors ?? fallback.required_sensors,
      });
      if (!parsed.success) throw new LlmInvalidOutputError(`第 ${i + 1} 个任务的机型或传感器参数无效`);

      let position: { x: number; y: number; z: number };
      let positionSource: ParsedTask['positionSource'];

      if (caller) {
        position = { x: caller.x, y: caller.y, z: caller.z ?? 0 };
        positionSource = 'caller';
      } else if (fromLlm) {
        position = { x: t.x as number, y: t.y as number, z: t.z ?? 0 };
        positionSource = 'llm';
      } else if (poi) {
        position = { x: poi.x, y: poi.y, z: 0 };
        positionSource = 'poi';
      } else {
        position = { x: 0, y: 0, z: 0 };
        positionSource = 'none';
        unresolved.push({
          index: i,
          place: (t.place_name || t.name || `任务${i + 1}`).trim(),
          suggestions: [],
        });
      }

      // 用户在弹框里能改名字：给了就以他填的为准，其次是模型归纳的任务名
      const name = caller?.name || t.name || t.place_name || `任务${i + 1}`;
      tasks.push({
        // id 用**地名**而不是任务名：同一地点叫「大昭寺巡检」还是「大昭寺」
        // 都应该落到同一行，免得每次换措辞就在 tasks 表里多一条。
        // 但**同一句话里**同地点出现多次（「两架去大昭寺」）必须拆成不同行：
        // 否则 id 撞车会让整批 INSERT ... ON CONFLICT 直接报错，一条都写不进去。
        id: nextTaskId(t.place_name || name, position, usedIds),
        name,
        place: t.place_name ?? null,
        craft: normalizeCraft(t.craft),
        poi,
        position,
        priority: t.priority ?? 'medium',
        // 弹框里用户确认/改过的载荷优先；没动过才用模型解析值
        payload_weight: caller?.payload_weight ?? t.payload_weight_kg ?? 0,
        required_uavs: parsed.data.required_uavs ?? 1,
        allowed_models: parsed.data.allowed_models ?? [],
        required_sensors: parsed.data.required_sensors ?? {},
        time_limit: t.time_limit_sec ?? null,
        positionSource,
        coordinateMissing: positionSource === 'none',
      });
    }

    // 有地名没落地 → 补齐候选建议后整单拒绝，并把完整任务点清单交回去给前端弹框
    // ── 4.5 任务点数按原文校准（补齐 + 收敛）─────────────────
    // 模型在这一步两头都会错，而且同一句式奇偶机数表现不一样（实测）：
    //   「派十架…五架去大昭寺，另外五架去八廓街」→ 压成 2 个任务（要补齐到 10）
    //   「派五架去大昭寺、八廓街」→ 自己拆成 5+5 共 10 个任务（要收敛回 2）
    // 所以以原文为准双向校准：原文点名了某地点几架就按点名值（多了收、少了补，每点一架）；
    // 没点名就是 1 对 1 —— 同一地点的重复点收掉，交给分配器。
    const quotas = placeQuotasInText(instruction, tasks.map((t) => t.place ?? ''));
    if (quotas.length > 0) {
      const quotaOf = new Map(quotas.map((q) => [q.place, q]));
      const byPlace = new Map<string, ParsedTask[]>();
      for (const task of tasks) {
        if (!task.place || !quotaOf.has(task.place)) continue;
        const list = byPlace.get(task.place) ?? [];
        list.push(task);
        byPlace.set(task.place, list);
      }

      const before = tasks.length;
      // 新架号从已有最大架号之后起跳，避免和模型已给的分组撞号
      let craftSeq = Math.max(0, ...tasks.map((t) => t.craft ?? 0));
      const emitted = new Set<string>();
      const calibrated: ParsedTask[] = [];
      const expandedNotes: string[] = [];
      const collapsedNotes: string[] = [];

      for (const task of tasks) {
        const place = task.place;
        if (!place || !byPlace.has(place)) {
          calibrated.push(task);
          continue;
        }
        if (emitted.has(place)) continue;
        emitted.add(place);

        const quota = quotaOf.get(place) as { count: number; explicit: boolean };
        const have = byPlace.get(place) as ParsedTask[];

        if (!quota.explicit || have.some(t => (t.required_uavs ?? 1) > 1)) {
          // 没明确指派 → 1 对 1：模型自己拆出来的**同一个点**的副本收掉。
          // 判重口径 = 同地点 + 同坐标 + 同载荷；坐标不同的点是真不同的点，不动。
          const kept: ParsedTask[] = [];
          let dropped = 0;
          for (const item of have) {
            const dup = kept.some(
              (k) =>
                Math.abs(k.position.x - item.position.x) < 1e-6 &&
                Math.abs(k.position.y - item.position.y) < 1e-6 &&
                k.required_uavs === item.required_uavs && k.priority === item.priority && k.time_limit === item.time_limit &&
                JSON.stringify(k.allowed_models) === JSON.stringify(item.allowed_models) &&
                JSON.stringify(k.required_sensors) === JSON.stringify(item.required_sensors) &&
                (k.payload_weight ?? 0) === (item.payload_weight ?? 0),
            );
            if (dup) dropped += 1;
            else kept.push(item);
          }
          if (dropped > 0) {
            // 模型自己拆的分组不算用户指派，清掉 craft 让它退回分配器
            collapsedNotes.push(`${place} ${have.length} → ${kept.length} 个点`);
            calibrated.push(...kept.map((t) => ({ ...t, craft: null })));
          } else {
            calibrated.push(...have);
          }
          continue;
        }

        // 明确点名 N 架去这个地点：多了收、少了补，每个点各占一架
        const need = quota.count;
        for (let k = 0; k < need; k += 1) {
          const base = have[Math.min(k, have.length - 1)];
          craftSeq += 1;
          // 同一地点要派多架时名字带上架次：否则确认弹框里 5 行「大昭寺」分不清谁是谁
          const name = `${base.name}（第 ${k + 1} 架）`;
          calibrated.push(
            k < have.length
              ? { ...base, name, craft: craftSeq }
              : { ...base, id: nextTaskId(place, base.position, usedIds), name, craft: craftSeq },
          );
        }
        if (have.length !== need) expandedNotes.push(`${place} ${have.length} → ${need} 个点`);
      }

      tasks.splice(0, tasks.length, ...calibrated);
      if (expandedNotes.length > 0) {
        warnings.push(
          `按原文指派校准：${expandedNotes.join('、')}（任务点 ${before} → ${tasks.length} 个，每架一趟）`,
        );
      }
      if (collapsedNotes.length > 0) {
        warnings.push(
          `没有点名每个地点几架，按 1 对 1 处理：${collapsedNotes.join('、')}` +
            `（任务点 ${before} → ${tasks.length} 个）`,
        );
      }
    }

    if (unresolved.length > 0) {
      // 展开会改下标：按展开后的 tasks 重算未落地清单
      unresolved.splice(
        0,
        unresolved.length,
        ...tasks
          .map((task, index) => ({ task, index }))
          .filter(({ task }) => task.coordinateMissing)
          .map(({ task, index }) => ({
            index,
            place: (task.place || task.name || `任务${index + 1}`).trim(),
            suggestions: [] as string[],
          })),
      );
      for (const miss of unresolved) {
        miss.suggestions = await this.poiRepo.suggest(miss.place);
      }
      const hintByIndex = new Map(unresolved.map((m) => [m.index, m.suggestions]));
      throw new PlaceNotFoundError(
        unresolved,
        tasks.map((t, index) => ({
          index,
          name: t.name,
          place: t.place,
          lon: t.poi?.lon ?? null,
          lat: t.poi?.lat ?? null,
          x: t.position.x,
          y: t.position.y,
          z: t.position.z,
          suggestions: hintByIndex.get(index) ?? [],
          resolved: !t.coordinateMissing,
          required_uavs: t.required_uavs,
          allowed_models: t.allowed_models,
          required_sensors: t.required_sensors,
          payload_weight: t.payload_weight,
        })),
      );
    }

    if (tasks.some((t) => t.positionSource === 'caller' && !t.poi)) {
      warnings.push('部分任务点的坐标来自弹框里手工确认的位置（没命中地名库），已按该点计算');
    }

    if (tasks.length === 0) {
      warnings.push('未从自然语言识别到任务，request.tasks 为空（Python 会返回 422）');
    }

    // ── 4.5 机数与架次：只派点名的 N 架，能对上「哪架飞哪些点」就锁定 ──
    // 用户一句话常同时给机数和分组：
    //   「派两架，一架依次巡航 A、B、C，另一架飞到 D」
    // 旧行为把库里所有 idle 机都塞给分配器，CW 就按 4 架分车。现在：
    //   ① MPNN 保留完整候选池，以 params.fleet_size 传递点名架数；
    //   ② 每个点带 craft 号时按架分组锁定 uav → 任务，不再交给分车算法。
    // 架数**以原文为准**，模型输出兜底：模型常常按自己分的组数回填 uav_count，
    // 用户说「派三架」而模型只分 2 组时会返回 2，把用户明确说的架数盖掉。
    const textCount = uavCountInText(instruction);
    const llmCount = normalizeCount(args.uav_count);
    const mentioned = textCount ?? llmCount;
    if (textCount !== null && llmCount !== null && textCount !== llmCount) {
      warnings.push(
        `原文是 ${textCount} 架，模型按 ${llmCount} 架分组 —— 以原文 ${textCount} 架为准`,
      );
    }

    // 模型没填 craft 时，用「第 N 架 / 另一架 / 剩下的」这类标记按地名位置兜底分组
    let craftOf = tasks.map((t) => t.craft);
    if (craftOf.every((c) => c === null)) {
      const places = tasks.map((t) => t.place ?? '');
      const ruled = places.every((p) => p.length > 0)
        ? splitCraftsByText(instruction, places)
        : null;
      if (ruled) craftOf = ruled;
    }

    const grouped = new Map<number, number[]>();
    craftOf.forEach((craft, i) => {
      if (craft === null) return;
      const list = grouped.get(craft) ?? [];
      list.push(i);
      grouped.set(craft, list);
    });
    // 每个点都说清了归哪一架才算「精确指派」；有一个没归就退回分配器分车
    const allGrouped = tasks.length > 0 && craftOf.every((c) => c !== null);

    let fleetSize = mentioned ?? (allGrouped ? grouped.size : uavs.length);
    if (grouped.size > fleetSize) {
      warnings.push(`分组里出现第 ${grouped.size} 架，比点名的 ${fleetSize} 架多 —— 按 ${grouped.size} 架派出`);
      fleetSize = grouped.size;
    }
    if (fleetSize > uavs.length) {
      if (uavs.length > 0) {
        warnings.push(
          `需要 ${fleetSize} 架，但库中 idle 无人机只有 ${uavs.length} 架 —— 已按 ${uavs.length} 架派`,
        );
      }
      fleetSize = uavs.length;
    }
    // 用户点名 3 架、模型却只分出 2 组时不能静默按 2 架执行：
    // 分组数少于点名数说明「谁归哪架」根本没落实，应退回分配器按 fleetSize 分车。
    const groupingShort =
      allGrouped && mentioned !== null && mentioned > 1 && grouped.size < mentioned;
    if (groupingShort) {
      warnings.push(
        `你说 ${mentioned} 架，但只识别出 ${grouped.size} 架的分工 —— 已按 ${fleetSize} 架交给分配器选机；` +
          '要锁定到具体某架请说「第 1 架去 A、第 2 架去 B」',
      );
    }
    const shared = tasks.some(t => (t.required_uavs ?? 1) > 1);
    const useGrouping = allGrouped && !groupingShort && !shared &&
      (grouped.size > 1 || /依次|按顺序|先.+再/.test(instruction));
    if (shared && mentioned === null) fleetSize = uavs.length;

    if (mentioned !== null && mentioned < uavs.length) {
      warnings.push(
        `库中有 ${uavs.length} 架待命，本次要求派出 ${mentioned} 架`,
      );
    }

    // 锚点只用**有真实坐标**的点：坐标缺失的点位置是 (0,0) 占位，
    // 拿它算距离会把挑机全拽到离原点最近的那几架（看起来就是「永远 01、02」）。
    const located = tasks.filter((t) => !t.coordinateMissing);
    const anchorOf = (list: ParsedTask[]): { x: number; y: number } =>
      list.length > 0
        ? {
            x: list.reduce((s, t) => s + t.position.x, 0) / list.length,
            y: list.reduce((s, t) => s + t.position.y, 0) / list.length,
          }
        : { x: 0, y: 0 };

    // 分组的架：用该架第一个「有坐标」的点挑最近的机；整组都没坐标才退回重心
    const slots = allGrouped
      ? [...grouped.entries()]
          .sort((a, b) => a[0] - b[0])
          .map(([craft, idxs]) => {
            const items = idxs.map((i) => tasks[i]);
            const withPos = items.filter((t) => !t.coordinateMissing);
            return { craft, anchor: (withPos[0] ?? items[0]).position };
          })
      : [];

    // 同基站（所有机坐标重合）时「覆盖增益」恒为 0，会退化成按电量/id 挑。
    // 改用载荷档位 + 历史架次选机，与 Python selection_penalty 同源。
    const sameSpot =
      uavs.length > 1 &&
      uavs.every(
        (u) =>
          Math.abs(u.position.x - uavs[0].position.x) < 0.5 &&
          Math.abs(u.position.y - uavs[0].position.y) < 0.5,
      );

    // 没分组：按「就近覆盖」挑 N 架（每架负责离它最近的点），不再取离重心最近的几架
    const { picked, byCraft } = useGrouping
      ? pickFleet(uavs, fleetSize, slots, anchorOf(located))
      : {
          picked: sameSpot
            ? pickFleetByCapability(uavs, tasks, fleetSize)
            : pickFleetByCoverage(
                uavs,
                fleetSize,
                (located.length > 0 ? located : tasks).map((t) => t.position),
              ),
          byCraft: new Map<number, UavRow>(),
        };

    const constrained = tasks.some(t => t.allowed_models?.length || Object.keys(t.required_sensors ?? {}).length);
    if (constrained && !useGrouping && picked.length < uavs.length) {
      const ordered = [...picked, ...uavs.filter(u => !picked.includes(u))];
      picked.splice(0, picked.length, ...equipmentFleet(ordered, tasks, fleetSize));
    }

    const crafts: CraftAssignment[] = [];
    const usedUavIds = new Set<string>();
    if (useGrouping) {
      for (const [craft, idxs] of [...grouped.entries()].sort((a, b) => a[0] - b[0])) {
        // 架号 → 机：优先用挑好的那架；机不够时再找一架还没被占的，绝不把两架的任务塞给同一架
        let uav = byCraft.get(craft);
        if (!uav || usedUavIds.has(uav.id)) {
          uav = picked.find((u) => !usedUavIds.has(u.id));
        }
        if (constrained) {
          const eligible = (u: UavRow) => !usedUavIds.has(u.id) &&
            idxs.every(i => supports(u, tasks[i])) &&
            idxs.reduce((sum, i) => sum + tasks[i].payload_weight, 0) <= u.max_payload;
          if (!uav || !eligible(uav)) {
            uav = picked.find(eligible) ?? uavs.find(eligible);
            if (!uav) throw new LlmInvalidOutputError('锁定分组没有可用的匹配机型、传感器或载荷，请调整分组');
            if (!picked.includes(uav)) {
              const idx = picked.findIndex(u => !usedUavIds.has(u.id));
              picked[idx] = uav;
            }
          }
        }
        if (!uav) {
          warnings.push(`第 ${craft} 架没有可用无人机，该组任务未指派`);
          continue;
        }
        usedUavIds.add(uav.id);
        const items = idxs.map((i) => tasks[i]);
        crafts.push({
          index: craft,
          uavId: uav.id,
          mode: items.length >= 2 ? 'tour' : 'single',
          returnHome: args.scenario.return_mode !== 'open',
          tasks: items.map((t) => ({
            id: t.id,
            name: t.name,
            place: t.place,
            position: t.position,
            cost: pairCost(uav, t),
          })),
        });
      }
    }
    // 只有「每个点都落到了某一架」才算锁定成功，否则退回分配器（不能让任务凭空消失）
    const assignedCount = crafts.reduce((n, c) => n + c.tasks.length, 0);
    const preciseAssignment = useGrouping && assignedCount === tasks.length;
    if (!preciseAssignment) crafts.length = 0;

    // 单机巡回（兼容旧字段）：只派 1 架且多点
    const singleCraftTour = fleetSize === 1 && tasks.length >= 2 && preciseAssignment;
    const returnHome = singleCraftTour && args.scenario.return_mode !== 'open';
    if (singleCraftTour) {
      warnings.push(
        `按单机多点巡回处理：1 架无人机依次飞 ${tasks.length} 个点` +
          `${returnHome ? '，末尾自动补返航段' : '，不返航'}（不拆成多架）`,
      );
    } else if (crafts.length >= 2) {
      warnings.push(
        `按你的指派分成 ${crafts.length} 架：` +
          crafts.map((c) => `${c.uavId} → ${c.tasks.map((t) => t.name).join('、')}`).join('；') +
          '（锁定到机，不再交给选机算法）',
      );
    } else if (mentioned !== null && mentioned > 1 && !preciseAssignment && tasks.length > 0) {
      warnings.push(`点名 ${mentioned} 架但没说每个点归谁，已按 ${fleetSize} 架交给分配器选机`);
    }
    if (preciseAssignment && crafts.length < fleetSize) {
      warnings.push(`${fleetSize - crafts.length} 架没有分到任务（你只安排了其中 ${crafts.length} 架）`);
    }

    // ── 5. 算法推导 ─────────────────────────────────────────
    const algorithm = shared && !options.algorithm ? 'mpnn_multi' : this.pickAlgorithm(args.scenario, options.algorithm);
    if (shared && !['auto', 'mpnn_multi'].includes(algorithm)) {
      throw new LlmInvalidOutputError('多机任务需要 auto 或 mpnn_multi');
    }
    if (options.algorithm) {
      warnings.push(
        `算法由请求指定为 ${options.algorithm}（仅按场景自动推导会是 ${this.pickAlgorithm(args.scenario)}）`,
      );
    }
    // Preserve the full pool: one versatile aircraft cannot fill several attendance slots.
    const selectFromPool = !preciseAssignment && mentioned !== null && fleetSize > 0 &&
      ['auto', 'mpnn_hungarian', 'mpnn_multi'].includes(algorithm);
    const params = selectFromPool ? { fleet_size: fleetSize } : this.pickParams(algorithm);

    // 写回 tasks 表：任务点变成可追溯的主数据，allocation_items.task_id 不再悬空
    if (tasks.length > 0) {
      try {
        const written = await this.taskRepo.upsertMany(
          tasks.map((t) => ({
            id: t.id,
            name: t.name,
            position: t.position,
            priority: t.priority,
            required_uavs: t.required_uavs,
            allowed_models: t.allowed_models,
            required_sensors: t.required_sensors,
            payload_weight: t.payload_weight,
            time_limit: t.time_limit,
          })),
        );
        if (written !== tasks.length) {
          warnings.push(`tasks 落库 ${written}/${tasks.length} 条，可能有重复地名被合并`);
        }
      } catch {
        warnings.push('tasks 落库失败：任务只在本次响应里返回，未写入 tasks 表');
      }
    }

    // ── 6. 组装 Python 报文，区分候选数量与要求出勤数量 ──
    const energyStrategy = args.scenario.charging === true ? 'auto' : 'none';
    const request: AllocateRequestOut = {
      uavs: selectFromPool ? [...picked, ...uavs.filter(u => !picked.includes(u))] : picked,
      require_all_uavs: selectFromPool,
      tasks: tasks.map(({ id, position, priority, payload_weight, time_limit, required_uavs, allowed_models, required_sensors }) => ({
        required_uavs,
        allowed_models,
        required_sensors,
        id,
        position,
        priority,
        payload_weight,
        time_limit,
      })),
      stations,
      algorithm,
      params,
      energy_strategy: energyStrategy,
    };

    // ── 7. 字段证据层 ───────────────────────────────────────
    const evidence = args.field_evidence ?? {};
    const fields: ParseResult['fields'] = {};
    for (const [k, v] of Object.entries(args.scenario)) {
      if (v !== null) fields[k] = { value: v, evidence: evidence[k] ?? [] };
    }
    // 机数与架次分组是 service 层算出来的，同样要给前端「凭什么这么派」的依据
    if (mentioned !== null) {
      fields.uav_count = { value: mentioned, evidence: evidence.uav_count ?? [] };
    }
    if (preciseAssignment) {
      fields.crafts = {
        value: crafts.map((c) => `${c.uavId} → ${c.tasks.map((t) => t.name).join(' → ')}`),
        evidence: evidence.craft ?? [],
      };
    }

    const desc = this.piFactory.describe();
    const result: ParseResult = {
      instruction,
      model: `${desc.provider}/${desc.model}`,
      scenario: args.scenario,
      tasks,
      request,
      fields,
      unsupported,
      unsupportedReason,
      warnings,
      uavCount: mentioned,
      fleetSize,
      crafts,
      preciseAssignment,
      singleCraftTour,
      returnHome,
      degraded: llm.degraded,
      altitude,
    };

    // ── 8. 可选：直接代调 Python ────────────────────────────
    // 已锁定到机（或单机巡回）时不调分配器：分车算法会重新分，把用户的指派打散。
    const tourMode = singleCraftTour || crafts.some((c) => c.mode === 'tour');
    if (options.execute) {
      if (tourMode) {
        warnings.push(
          '按架锁定的任务不调分配器（会被重新选机）：航线请走 /airspace/plan-route，每架一条',
        );
      } else if (picked.length === 0 || tasks.length === 0) {
        warnings.push('execute 已跳过：uavs 或 tasks 为空，Python 会直接 422');
      } else if (preciseAssignment) {
        // 用户点名了「哪架飞哪些点」：直接按锁定结果回，不再让分配器换机
        result.allocation = {
          allocations: crafts.flatMap((c) =>
            c.tasks.map((t) => ({ uav_id: c.uavId, task_id: t.id, estimated_cost: t.cost })),
          ),
          unassigned_tasks: [],
          algorithm_used: 'locked',
        };
        warnings.push('已按你的指派锁定 uav → 任务，本次没有调用选机算法');
      } else {
        result.allocation = await this.pythonClient.allocateTasks(
          request as unknown as Record<string, unknown>,
          60000,
        );
      }
    }

    return result;
  }

  health() {
    return this.piFactory.describe();
  }

  /** 场景 → 算法：按是否允许串飞选择 MPNN 解码方式 */
  private pickAlgorithm(s: ScenarioOut, override?: string): string {
    if (override) return override;
    if (s.access_mode == null) return 'auto';
    if (s.access_mode === 'multi') return ALGORITHM_BY_MODE.multi;
    return ALGORITHM_BY_MODE.single;
  }

  /** de 的默认种群/代数按任务规模给一档，其余算法无参数 */
  private pickParams(algorithm: string): Record<string, unknown> | null {
    if (algorithm !== 'de') return null;
    return { pop_size: 40, generations: 60 };
  }

  /**
   * 调 pi-ai，取出 emit_plan 工具调用参数。
   *
   * deepseek-flash 偶发「只回空文本、不吐 tool call」，一次失败不代表句子没法解析，
   * 所以这里：① 先原样重试一次（带一句"请直接调用工具"的提示）；
   * ② 仍失败就用 POI 词典规则兜底，保证对话永远能出结果。
   */
  private async callLlm(instruction: string): Promise<{ args: EmitPlanArgs; degraded: boolean }> {
    let lastErr: Error | null = null;
    for (let attempt = 0; attempt < 2; attempt += 1) {
      try {
        return { args: await this.invokeLlm(instruction, attempt > 0), degraded: false };
      } catch (err) {
        lastErr = err as Error;
        this.logger.warn(`LLM 解析第 ${attempt + 1} 次失败: ${lastErr.message}`);
        // 超时再重试只会把延迟翻倍，直接走兜底
        if (err instanceof LlmTimeoutError) break;
      }
    }

    const ruled = await this.ruleParse(instruction);
    if (ruled) {
      this.logger.warn('LLM 未产出 emit_plan，已按 POI 词典规则兜底解析');
      return { args: ruled, degraded: true };
    }
    throw lastErr ?? new LlmInvalidOutputError('模型未返回可解析结果');
  }

  private async invokeLlm(instruction: string, nudge: boolean): Promise<EmitPlanArgs> {
    const content = nudge
      ? `${instruction}\n\n（上一次你没有调用 emit_plan。请立刻调用 emit_plan 工具，不要输出任何文字说明。）`
      : instruction;
    const context = {
      systemPrompt: `${NL_INTENT_SYSTEM_PROMPT}\n${NL_INTENT_GROUP_PROMPT}`,
      messages: [{ role: 'user' as const, content, timestamp: Date.now() }],
      tools: [await getEmitPlanTool()],
    };

    let resp;
    try {
      resp = await this.piFactory.complete(context);
    } catch (err) {
      const msg = (err as Error).message ?? String(err);
      if (/abort|timeout|The operation was aborted/i.test(msg)) {
        throw new LlmTimeoutError(`LLM 调用超时（>${this.piFactory.timeoutMs}ms）`);
      }
      throw new LlmError(`LLM 调用失败: ${msg}`);
    }

    const toolCall = resp.content.find((b) => b.type === 'toolCall');
    if (!toolCall || toolCall.type !== 'toolCall' || toolCall.name !== 'emit_plan') {
      const text = resp.content
        .filter((b) => b.type === 'text')
        .map((b) => (b.type === 'text' ? b.text : ''))
        .join('');
      throw new LlmInvalidOutputError(
        `模型未按要求调用 emit_plan 工具。模型回复: ${text.slice(0, 200)}`,
      );
    }

    const args = toolCall.arguments as unknown as EmitPlanArgs;
    if (!args || typeof args !== 'object' || !args.scenario) {
      throw new LlmInvalidOutputError('emit_plan 参数缺少 scenario 字段');
    }
    return args;
  }

  /**
   * 规则兜底：从原文里按地名库最长匹配抠出地名 + 机数 + 返航/充电等关键词。
   * 只覆盖"给几个点、派几架、要不要回来"这类主路径，复杂的场景识别仍靠模型。
   */
  private async ruleParse(instruction: string): Promise<EmitPlanArgs | null> {
    const places = await this.poiRepo.matchInText(instruction);
    if (places.length === 0) return null;

    const single = uavCountInText(instruction) === 1 && places.length >= 2;
    const open = /(不用回来|不返航|单程|一次性投放)/.test(instruction);
    const depot = /(返航|回基地|返回起点|回机库|回到出发点)/.test(instruction);
    const evidence: Record<string, string[]> = {};
    if (single) evidence.access_mode = ['一架'];
    if (open || depot) evidence.return_mode = [open ? '不用回来' : '返航'];
    if (/(充电|换电|补电)/.test(instruction)) evidence.charging = ['充电/换电'];
    if (/(紧急|加急|最急|优先)/.test(instruction)) evidence.priority_mix = ['紧急/优先'];

    // 高度兜底：规则层只认「80米 / 高度 80 / 100 米高」这类直白写法，其它交给弹框问
    const altMatch = instruction.match(/(\d+(?:\.\d+)?)\s*(?:米|m(?![a-z])|公尺)/i);
    const alt = altMatch ? Number(altMatch[1]) : null;
    if (alt !== null && Number.isFinite(alt) && alt > 0) evidence.flight_altitude_m = [altMatch![0]];

    return {
      scenario: {
        // 一架机跑多个点 = 一机多目标巡回；只有一个点 = 一对一
        access_mode: places.length > 1 ? 'multi' : 'single',
        return_mode: open ? 'open' : depot ? 'depot' : null,
        cooperative: null,
        has_dependencies: null,
        time_windows: /(点前|时间窗|deadline|限时)/i.test(instruction) ? true : null,
        priority_mix: evidence.priority_mix ? true : null,
        heterogeneous: null,
        charging: evidence.charging ? true : null,
        time_budget_ms: null,
        flight_altitude_m: alt !== null && alt > 0 ? alt : null,
      },
      tasks: places.map(p => ({
        name: p + '巡航', place_name: p, ...placeEquipment(instruction, places, p),
      })),
      uav_count: uavCountInText(instruction),
      field_evidence: evidence,
    };
  }
}

export class LlmError extends Error {}
export class LlmTimeoutError extends LlmError {}
export class LlmInvalidOutputError extends LlmError {}

/** 地名查不到 → 422。携带候选与完整任务点清单，让前端弹框补位置/高度 */
export class PlaceNotFoundError extends Error {
  constructor(
    readonly missing: Array<{ index: number; place: string; suggestions: string[] }>,
    readonly tasks: ClarifyTaskInfo[] = [],
  ) {
    super(`未识别到真实地名: ${missing.map((m) => m.place).join('、')}`);
  }
}

/** 任务 id：地名 + 坐标哈希 —— 重复解析同一地点复用同一行，不越攒越多 */
function taskIdFor(name: string, pos: { x: number; y: number }): string {
  const h = createHash('sha1')
    .update(`${normPlace(corePlace(name))}|${pos.x.toFixed(2)}|${pos.y.toFixed(2)}`)
    .digest('hex')
    .slice(0, 12);
  return `nl-${h}`;
}

/**
 * 本批内不撞车的任务 id。
 *
 * 语义：**一个任务 = 地点 × 架次**。
 * - 跨指令：同一地点仍复用同一行（保持「不越攒越多」的原设计）。
 * - 同指令：同一地点出现多次（「两架去大昭寺」）必须拆成不同行 —— 否则 id 撞车，
 *   `INSERT ... ON CONFLICT (id) DO UPDATE` 会因「一行被影响两次」整批报错，
 *   任务一条都写不进库（表现为 warnings 里的「tasks 落库失败」）。
 *
 * 第一次出现用裸 id（与历史数据兼容），第二个起追加 `-2` / `-3`…
 */
export function nextTaskId(
  name: string,
  pos: { x: number; y: number },
  used: Map<string, number>,
): string {
  const base = taskIdFor(name, pos);
  const seen = used.get(base) ?? 0;
  used.set(base, seen + 1);
  return seen === 0 ? base : `${base}-${seen + 1}`;
}
