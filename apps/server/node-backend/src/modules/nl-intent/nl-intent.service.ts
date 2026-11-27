// NL Intent Service — 编排：自然语言 → LLM 结构化解析 → 组装 Python /tasks/allocate 报文
//
// 分工：
//   LLM   只负责「理解」（scenario + tasks + 字段证据）
//   Service 负责「拼装」（读库取 uavs/stations、推导算法、坐标兜底、诊断信息）
//   Python 只负责「求解」（分配 + 可选充电规划）
//
// 这样换后端契约时只改本文件，不用重新调 prompt。

import { Injectable, Logger } from '@nestjs/common';
import { createHash } from 'node:crypto';
import { PythonBackendClient } from '@/clients';
import { PiAiFactory } from './llm/pi-ai.factory';
import { getEmitPlanTool } from './llm/scenario.tool';
import { NL_INTENT_SYSTEM_PROMPT } from './llm/prompt';
import {
  ResourceRepo,
  type StationRow,
  type UavRow,
} from './repositories/resource.repo';
import { PoiRepo, corePlace, normPlace, type PoiHit } from './repositories/poi.repo';
import { TaskRepo } from './repositories/task.repo';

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

interface LlmTaskOut {
  name: string;
  /** 用户嘴里说的地名（"色拉寺""八廓街"），坐标只能由它查库得到 */
  place_name?: string;
  priority?: 'low' | 'medium' | 'high' | 'urgent';
  payload_weight_kg?: number;
  time_limit_sec?: number;
  x?: number;
  y?: number;
  z?: number;
}

interface EmitPlanArgs {
  scenario: ScenarioOut;
  tasks: LlmTaskOut[];
  field_evidence?: Record<string, string[]>;
  unsupported_reason?: string;
}

// ── 对外返回形状 ──────────────────────────────────────────────

/** 可直接 POST 给 Python /api/v1/tasks/allocate 的报文 */
export interface AllocateRequestOut {
  uavs: UavRow[];
  tasks: Array<{
    id: string;
    position: { x: number; y: number; z: number };
    priority: string;
    payload_weight: number;
    time_limit: number | null;
  }>;
  stations: StationRow[];
  algorithm: string;
  params: Record<string, unknown> | null;
  energy_strategy: string;
}

export interface ParsedTask {
  id: string;
  name: string;
  /** 用户说的地名（LLM 原样），没提到则为 null */
  place: string | null;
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

/**
 * 422 时带回去的「任务点清单」：前端据此弹框，让用户逐点补位置与高度。
 * 已落地的点也一并返回，前端按下标回传 locations 时才能对齐。
 */
export interface ClarifyTaskInfo {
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
  single: 'hungarian',
  multi: 'cw',
};

const CN_DIGIT: Record<string, number> = {
  零: 0, 一: 1, 二: 2, 两: 2, 三: 3, 四: 4, 五: 5, 六: 6, 七: 7, 八: 8, 九: 9,
};

/** 中文数字（1–99）或阿拉伯数字 → number；解析不出返回 null */
function parseCount(raw: string): number | null {
  if (/^\d+$/.test(raw)) return Number(raw);
  if (raw === '十') return 10;
  const m = raw.match(/^([一二两三四五六七八九])?十([一二三四五六七八九])?$/);
  if (m) return (m[1] ? CN_DIGIT[m[1]] : 1) * 10 + (m[2] ? CN_DIGIT[m[2]] : 0);
  if (raw.length === 1 && raw in CN_DIGIT) return CN_DIGIT[raw];
  return null;
}

/** 从自然语言里抠「N 架 / N 台」的机数，用于和库里 idle 机数对账 */
export function uavCountInText(text: string): number | null {
  const m = text.match(/(\d+|[零一二两三四五六七八九十]{1,3})\s*(?:架|台)/);
  return m ? parseCount(m[1]) : null;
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
      locations?: Array<{ x: number; y: number; z?: number; name?: string }>;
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

    if (args.scenario.time_budget_ms !== null && (args.scenario.time_budget_ms ?? 0) <= 0) {
      warnings.push(`time_budget_ms=${args.scenario.time_budget_ms} 非正，已置 null`);
      args.scenario.time_budget_ms = null;
    }
    if (args.scenario.time_budget_ms !== null) {
      warnings.push(
        `time_budget_ms=${args.scenario.time_budget_ms} 仅作场景描述：Python /tasks/allocate 不支持求解时限，已忽略`,
      );
    }
    if (args.scenario.return_mode && args.scenario.return_mode !== 'open') {
      warnings.push(
        `return_mode=${args.scenario.return_mode} 分配器本身不算返航：返航段需由 /airspace/plan-route 的 returnToStart 补`,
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
    const mentionedCount = uavCountInText(instruction);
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

    // 行数取两者最大值：弹框里补出来的点可能比 LLM 识别到的任务还多
    // （「三个点」这种没名没坐标的话，模型给不出任务，全靠用户点图）
    const total = Math.max(rawTasks.length, injected.length);

    for (let i = 0; i < total; i += 1) {
      const t: LlmTaskOut = rawTasks[i] ?? { name: '' };
      const fromLlm = t.x !== undefined && t.y !== undefined;
      const key = normPlace(corePlace(t.place_name));
      const poi = key ? (poiMap.get(key) ?? null) : null;
      const caller = injected[i];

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
        // 都应该落到同一行，免得每次换措辞就在 tasks 表里多一条
        id: taskIdFor(t.place_name || name, position),
        name,
        place: t.place_name ?? null,
        poi,
        position,
        priority: t.priority ?? 'medium',
        payload_weight: t.payload_weight_kg ?? 0,
        time_limit: t.time_limit_sec ?? null,
        positionSource,
        coordinateMissing: positionSource === 'none',
      });
    }

    // 有地名没落地 → 补齐候选建议后整单拒绝，并把完整任务点清单交回去给前端弹框
    if (unresolved.length > 0) {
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
        })),
      );
    }

    if (tasks.some((t) => t.positionSource === 'caller' && !t.poi)) {
      warnings.push('部分任务点的坐标来自弹框里手工确认的位置（没命中地名库），已按该点计算');
    }

    if (tasks.length === 0) {
      warnings.push('未从自然语言识别到任务，request.tasks 为空（Python 会返回 422）');
    }

    // ── 4.5 单机巡回判定 ────────────────────────────────────
    // 「只派一架无人机巡航 A、B、C」的语义是**一架机依次飞完三个点**，
    // 不能当三个独立任务丢给分配器 —— 那会被 CW/匈牙利拆成多架。
    const mentioned = uavCountInText(instruction);
    const singleCraftTour = tasks.length >= 2 && mentioned === 1;
    const returnHome = singleCraftTour && args.scenario.return_mode !== 'open';
    if (singleCraftTour) {
      warnings.push(
        `按单机多点巡回处理：1 架无人机依次飞 ${tasks.length} 个点` +
          `${returnHome ? '，末尾自动补返航段' : '，不返航'}（不再按多机分车）`,
      );
    } else if (mentioned !== null && mentioned !== uavs.length) {
      warnings.push(
        `自然语言提到 ${mentioned} 架，但库中 idle 无人机 ${uavs.length} 架 —— 实际按 ${uavs.length} 架分配`,
      );
    }

    // 写回 tasks 表：任务点变成可追溯的主数据，allocation_items.task_id 不再悬空
    if (tasks.length > 0) {
      try {
        const written = await this.taskRepo.upsertMany(
          tasks.map((t) => ({
            id: t.id,
            name: t.name,
            position: t.position,
            priority: t.priority,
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

    // ── 5. 算法推导 ─────────────────────────────────────────
    const algorithm = this.pickAlgorithm(args.scenario, options.algorithm);
    if (options.algorithm) {
      warnings.push(
        `算法由请求指定为 ${options.algorithm}（仅按场景自动推导会是 ${this.pickAlgorithm(args.scenario)}）`,
      );
    }
    const params = this.pickParams(algorithm);

    // ── 6. 组装 Python 报文 ─────────────────────────────────
    const energyStrategy = args.scenario.charging === true ? 'auto' : 'none';
    const request: AllocateRequestOut = {
      uavs,
      tasks: tasks.map(({ id, position, priority, payload_weight, time_limit }) => ({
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
      singleCraftTour,
      returnHome,
      degraded: llm.degraded,
      altitude,
    };

    // ── 8. 可选：直接代调 Python ────────────────────────────
    if (options.execute) {
      if (singleCraftTour) {
        warnings.push(
          '单机巡回不调分配器（会被拆成多架）：航线请走 /airspace/plan-route，一次规划完所有停靠点',
        );
      } else if (uavs.length === 0 || tasks.length === 0) {
        warnings.push('execute 已跳过：uavs 或 tasks 为空，Python 会直接 422');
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

  /** 场景 → 算法：异构/大机群优先 de，多目标巡回用 cw，其余一对一用 hungarian */
  private pickAlgorithm(s: ScenarioOut, override?: string): string {
    if (override) return override;
    if (s.heterogeneous === true) return 'de';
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
      systemPrompt: NL_INTENT_SYSTEM_PROMPT,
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
      tasks: places.map((p) => ({ name: `${p}巡航`, place_name: p })),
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
