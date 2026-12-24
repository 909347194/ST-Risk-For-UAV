// 任务编排 store — 对话驱动 + 手动工具共用同一套执行逻辑

import { defineStore } from 'pinia';
import { computed, reactive, ref, watch } from 'vue';
import { errorText, nodeApi, parseClarifyPayload } from '@/api/node';
import type { AdaptabilityResult } from '@/api/types';
import { pythonApi, type TaskPayload } from '@/api/python';
import type {
  AllocationResult,
  ClarifyTaskInfo,
  ClearanceResult,
  ParseResult,
  ParsedTask,
  PlanResult,
  PlanRouteResult,
  Uav,
} from '@/api/types';
import { isDirectRoute } from '../lib/missionIntent';
import { useFleetStore } from './fleet';
import { useSessionStore } from './session';
import { localToLonLat, lonLatToLocal } from '../lib/geo';
import { fmtDistance, fmtDuration, PRIORITY_TEXT } from '../lib/format';

/** pp1 的真高带（agl_min_m=10 / agl_max_m=120），越界会直接 out_of_flight_band 502 */
const ALT_MIN_M = 10;
const ALT_MAX_M = 120;

function clampAlt(value: number): number {
  return Math.max(ALT_MIN_M, Math.min(ALT_MAX_M, value));
}

/**
 * 航点平均间距（米）。
 *
 * 规划库把每一段固定重采样到 60 个节点，航点数因此只反映"有几段"、不反映远近；
 * 间距才看得出这条航线被离散得粗不粗（1.8 km ≈ 30 m/点，9.5 km ≈ 160 m/点）。
 */
export function avgSpacing(distance: number, waypoints: number): number | null {
  if (!Number.isFinite(distance) || !Number.isFinite(waypoints) || waypoints < 2) return null;
  return distance / (waypoints - 1);
}

export type PickTarget = 'start' | 'goal' | 'task' | null;

/**
 * 「补充任务点」弹框里的一行。
 *
 * 位置可能来自地名库/模型（fromParse=true），也可能是空白等用户点图；
 * 高度按点单独给，确认后随 locations 回传，成为该任务点的 z。
 */
export interface ClarifyRow {
  key: string;
  name: string;
  lon: number | null;
  lat: number | null;
  /** 该任务点高度（米，相对地面）；null = 没指定，规划时按「楼顶+10 / 空地 10」自动定 */
  alt: number | null;
  /** 自动判定出来的高度（楼顶/空地），仅用于回显；alt 为 null 时以它为准 */
  autoAlt: number | null;
  /**
   * 该任务点的载荷（kg）。
   * 解析阶段识别到就预填（「送 7 公斤物资」→7），用户可在弹框里改；
   * null = 没识别到也没填，落库按 0 处理。
   */
  payload: number | null;
  /** 地名没命中时库里的相似项，纯提示 */
  suggestions: string[];
  /** 位置是解析阶段就定下来的（不是用户刚点的） */
  fromParse: boolean;
}

export interface TaskPoint {
  id: string;
  name: string;
  lon: number;
  lat: number;
  priority: string;
}

export type MissionTaskKind = 'route' | 'allocation';

export interface RoutePoint {
  lon: number;
  lat: number;
  z: number;
}

/** 一条航线里的一段：去某个停靠点，或返航 */
export interface MissionLeg {
  kind: 'go' | 'return';
  from: { lon: number; lat: number };
  to: { lon: number; lat: number };
  distance: number;
  duration: number;
  waypoints: RoutePoint[];
}

/** 单机多点巡回的完整航线（去程各段 + 可选返航段） */
export interface MissionRoute {
  /** 依次经过的停靠点（带名字，地图上编号显示） */
  stops: Array<{ name: string; lon: number; lat: number }>;
  legs: MissionLeg[];
  /** 全部航点（画整条线用） */
  waypoints: RoutePoint[];
  totalDistance: number;
  estimatedTime: number;
  waypointCount: number;
  altitude: number;
  returnHome: boolean;
  algorithm: string;
}

/** 一个「任务」= 一句话识别出来的作业，带自己的航线；点它只显示它的航线 */
export interface MissionTask {
  id: string;
  /** AI 归纳的短名，如「布达拉宫 → 八廓街」「大昭寺」 */
  title: string;
  kind: MissionTaskKind;
  instruction: string;
  createdAt: string;
  start: { lon: number; lat: number };
  goal: { lon: number; lat: number };
  alt: number;
  uavId: string;
  algorithm: 'astar' | 'rrt';
  /** 单段航线；单机巡回时为 null，看 route */
  plan: PlanResult | null;
  /** 单机多点巡回的整条航线 */
  route?: MissionRoute | null;
  assignee: string | null;
  status: 'ready' | 'pending' | 'failed';
  /** 终点那个任务点的载荷 (kg)；用户没说过就是 null。风险评估默认按它预填 */
  payload?: number | null;
}

export interface LastAction {
  title: string;
  status: 'ok' | 'fail';
  detail: string;
  ts: string;
}

/** 地图上的一条待画航线：任务卡里的单段 plan 或巡回 route */
export interface VisibleRoute {
  id: string;
  title: string;
  plan: PlanResult | null;
  route: MissionRoute | null;
  /** 是否为当前选中的任务：其余航线降为半透明，避免抢焦点 */
  active: boolean;
  /** 配色序号：任务卡上的色块与地图上的线用同一个，保证能对上 */
  colorIndex: number;
}

const DEFAULT_START = { lon: 91.1173563, lat: 29.6579511 };
const DEFAULT_GOAL = { lon: 91.1313483, lat: 29.6516869 };

export const useMissionStore = defineStore('workspace-mission', () => {
  const draft = reactive({
    start: { ...DEFAULT_START },
    goal: { ...DEFAULT_GOAL },
    flightAltitude: 80,
    algorithm: 'astar' as 'astar' | 'rrt',
    /**
     * 任务分配算法：默认 `auto`，由后端按场景自动选（一架一趟优先、机不够分才串飞）。
     * 不给用户选——用户选它会直接改变"有几个点去不了"，那不是用户该承担的决定。
     * 只有用户在话里明确点名算法（"用匈牙利"）时才按他说的走。
     */
    allocationAlgorithm: 'auto' as 'auto' | 'mpnn_hungarian' | 'mpnn_multi' | 'hungarian' | 'auction' | 'de' | 'cw',
    speed: 12,
    searchMargin: 150,
    taskId: 'task-01',
  });

  const plan = ref<PlanResult | null>(null);
  const allocation = ref<AllocationResult | null>(null);
  const adaptability = ref<{ results: AdaptabilityResult[]; engine: string; best: string | null } | null>(null);
  const risk = ref<Record<string, unknown> | null>(null);
  const parseResult = ref<ParseResult | null>(null);
  const taskPoints = ref<TaskPoint[]>([]);
  /** 左侧「任务」栏的数据源：每次识别到任务就追加一条 */
  const tasks = ref<MissionTask[]>([]);
  const activeTaskId = ref<string | null>(null);
  const clearance = ref<ClearanceResult | null>(null);
  const picking = ref<PickTarget>(null);
  const busy = ref<'' | 'plan' | 'parse' | 'allocate' | 'adapt' | 'risk' | 'monitor'>('');
  const chatBusy = ref(false);

  /** 逐条规划的进度：多机派单时每条航线一个任务 */
  interface PlanJob {
    label: string;
    status: 'pending' | 'running' | 'done' | 'failed';
    startedAt: number;
    elapsedMs: number;
    estimatedMs: number;
  }
  const planProgress = ref<{ items: PlanJob[]; startedAt: number } | null>(null);

  /** 规划耗时的粗略预估（含往返）
   *
   * 实测：1.6 km≈1 s、4 km≈9 s、7.4 km≈50 s，单段耗时随距离超线性增长。
   * 这里只求"大致量级"，用于给用户一个等待预期，不参与任何决策。
   */
  function estimatePlanMs(distanceM: number): number {
    const km = Math.max(distanceM, 200) / 1000;
    const oneWaySec = Math.min(180, Math.max(2, Math.pow(km / 1.6, 2.2)));
    return oneWaySec * 2 * 1000;   // 去 + 返
  }

  function beginPlanProgress(items: Array<{ label: string; distanceM: number }>): void {
    planProgress.value = {
      items: items.map((it) => ({
        label: it.label,
        status: 'pending',
        startedAt: 0,
        elapsedMs: 0,
        estimatedMs: estimatePlanMs(it.distanceM),
      })),
      startedAt: Date.now(),
    };
  }

  function markPlanRunning(index: number): void {
    const job = planProgress.value?.items[index];
    if (!job) return;
    job.status = 'running';
    job.startedAt = Date.now();
  }

  function markPlanDone(index: number, ok = true): void {
    const job = planProgress.value?.items[index];
    if (!job) return;
    job.status = ok ? 'done' : 'failed';
    job.elapsedMs = job.startedAt ? Date.now() - job.startedAt : 0;
  }

  /** 留一会儿完成态再收起，避免"闪一下就没了" */
  function endPlanProgress(delayMs = 2500): void {
    if (!planProgress.value) return;
    window.setTimeout(() => {
      planProgress.value = null;
    }, delayMs);
  }
  const lastAction = ref<LastAction | null>(null);
  const routeVersion = ref(0);
  const focus = ref<{ lon: number; lat: number; alt: number; ts: number } | null>(null);
  const mapNotice = ref('');

  /**
   * 补点弹框状态：自然语言里没识别到任务点位置 / 高度时打开。
   * rows 就是弹框里的表单项，地图选点直接写回对应行，确认后按行生成 locations。
   */
  const clarify = reactive({
    open: false,
    instruction: '',
    reason: '',
    rows: [] as ClarifyRow[],
    /** 正在地图上给哪一行选点（此时弹框让位，地图可点） */
    pickingKey: null as string | null,
    error: '',
    submitting: false,
    /**
     * 解析已经成功、只是缺位置/高度时保留这份结果：
     * 确认后就地打补丁，不再多花一次模型调用（也避免两次解析任务对不上）。
     * 首次解析就 422 时为 null，需要带坐标重新解析。
     */
    parsed: null as ParseResult | null,
  });

  const canPlan = computed(() => Boolean(draft.start.lon && draft.goal.lon));

  /** 当前任务如果是单机巡回，返回整条航线（去程各段 + 返航段） */
  const activeRoute = computed<MissionRoute | null>(() => {
    const task = tasks.value.find((t) => t.id === activeTaskId.value);
    return task?.route ?? null;
  });

  /**
   * 地图上默认把**所有已算好航线的任务**都画出来。
   *
   * 以前只画 activeTaskId 那一条：派三架无人机时图上只有一条线，用户得逐条点开
   * 才能看到全貌，也没法判断航线之间有没有打架。
   */
  const showAllRoutes = ref(true);

  /** 地图要画的航线清单：任务卡里已算好的 + 手动规划出来的那条 */
  const visibleRoutes = computed<VisibleRoute[]>(() => {
    const items: VisibleRoute[] = [];
    for (const task of tasks.value) {
      if (!task.route && !task.plan) continue;
      items.push({
        id: task.id,
        title: task.title,
        plan: task.plan,
        route: task.route ?? null,
        active: task.id === activeTaskId.value,
        colorIndex: items.length,
      });
    }
    // 手动规划的单段航线不属于任何任务卡，也要画
    const orphan = plan.value && !tasks.value.some((t) => t.plan === plan.value);
    if (orphan) {
      items.push({
        id: '__draft__',
        title: '当前航线',
        plan: plan.value,
        route: null,
        active: true,
        colorIndex: items.length,
      });
    }
    if (showAllRoutes.value) return items;
    const only = items.filter((item) => item.active);
    return only.length > 0 ? only : items.slice(-1);
  });

  /** 把视野拉到一组任务上：多条航线同时可见时用，避免只盯着第一条 */
  function fitTasks(list: MissionTask[]): void {
    const points = list.flatMap((t) => [t.start, t.goal]);
    if (points.length === 0) return;
    const lons = points.map((p) => p.lon);
    const lats = points.map((p) => p.lat);
    const spanM = Math.max(
      (Math.max(...lons) - Math.min(...lons)) * 96000,
      (Math.max(...lats) - Math.min(...lats)) * 111000,
    );
    focus.value = {
      lon: (Math.min(...lons) + Math.max(...lons)) / 2,
      lat: (Math.min(...lats) + Math.max(...lats)) / 2,
      alt: Math.max(1400, spanM * 1.6),
      ts: Date.now(),
    };
  }

  /**
   * 右侧「航程 / 预计 / 航点 / 点距 / 高度」统一口径：巡回看整条航线，单段看 plan。
   *
   * ``spacing`` 是航点平均间距。规划库把**每一段**固定重采样到 60 个节点
   * （``NLP_N_RESAMPLE``），所以航点数只跟"这条航线有几段"有关、与距离无关：
   * 1.8 km 和 9.5 km 的单段都是 60 点，两段（去+返）拼起来 119 点。光看数字
   * 读不出任何信息，真正有信息量的是间距——9.5 km 那条平均 160 m 才一个点。
   */
  const routeStats = computed(() => {
    const route = activeRoute.value;
    if (route) {
      return {
        distance: route.totalDistance,
        duration: route.estimatedTime,
        waypoints: route.waypointCount,
        spacing: avgSpacing(route.totalDistance, route.waypointCount),
        alt: route.altitude,
        stops: route.stops.length,
        returnHome: route.returnHome,
      };
    }
    const p = plan.value;
    if (!p) return null;
    return {
      distance: p.plan.totalDistance,
      duration: p.plan.estimatedTime,
      waypoints: p.plan.waypointCount,
      spacing: avgSpacing(p.plan.totalDistance, p.plan.waypointCount),
      alt: p.flightAltitude ?? 0,
      stops: 1,
      returnHome: false,
    };
  });

  function setLastAction(title: string, status: 'ok' | 'fail', detail: string) {
    lastAction.value = { title, status, detail, ts: new Date().toISOString() };
  }

  /**
   * 风险评估的默认入参：跟着「当前任务」走。
   *
   * 以前风险面板的任务位置永远停在基站坐标，和刚派的任务点毫无关系，用户得自己
   * 抄一遍经纬度——系统叫「时空风险评估与任务分配」，风险这一半却要手填。
   * 位置取任务终点（巡回取最后一个停靠点），载荷取该点载荷，无人机取执行的那一架。
   */
  const riskTarget = computed(() => {
    const task = tasks.value.find((t) => t.id === activeTaskId.value);
    if (!task) return null;
    const stops = task.route?.stops ?? [];
    const last = stops[stops.length - 1];
    return {
      taskId: task.id,
      title: task.title,
      uavId: task.assignee ?? task.uavId,
      lon: last?.lon ?? task.goal.lon,
      lat: last?.lat ?? task.goal.lat,
      payload: task.payload ?? null,
    };
  });

  /** 把风险面板入参对齐到当前任务；没有任务时什么都不动，返回 false */
  function applyRiskTarget(): boolean {
    const target = riskTarget.value;
    if (!target) return false;
    draft.goal = { lon: target.lon, lat: target.lat };
    const fleet = useFleetStore();
    if (target.uavId && fleet.uavs.some((u) => u.id === target.uavId)) {
      fleet.selectedUavId = target.uavId;
    }
    return true;
  }

  /**
   * 长任务取消。
   *
   * 派单实测要 18–63 秒（五机五点 63 s、单机四点串飞 56 s），以前只能干等。
   * 这里给每个长请求挂一个 AbortSignal：用户点「取消」就 abort，
   * 请求立刻失败、各流程在 catch 里识别出是取消而不是错误，不留半成品任务卡。
   */
  let opCtl: AbortController | null = null;

  /** 取当前这次长任务的 signal；上一次被取消过就换一个新的 */
  function opSignal(): AbortSignal {
    if (!opCtl || opCtl.signal.aborted) opCtl = new AbortController();
    return opCtl.signal;
  }

  function isAborted(err: unknown): boolean {
    const e = err as { name?: string; code?: string; aborted?: boolean };
    return (
      e?.name === 'AbortedError' ||
      e?.name === 'CanceledError' ||
      e?.code === 'ERR_CANCELED' ||
      e?.aborted === true
    );
  }

  function abortedError(): Error {
    const err = new Error('已取消');
    err.name = 'AbortedError';
    return err;
  }

  /** 是否有长任务在跑（界面据此显示「取消」按钮） */
  const canCancel = computed(
    () =>
      chatBusy.value ||
      busy.value === 'plan' ||
      busy.value === 'allocate' ||
      busy.value === 'parse' ||
      // 弹框确认后的规划阶段 busy 是空的，只有进度条在跑
      planProgress.value !== null,
  );

  /** 用户点「取消」：中断当前这次长任务 */
  function cancelRunning(): void {
    if (!opCtl || opCtl.signal.aborted) return;
    opCtl.abort();
    opCtl = null;
  }

  /** 取消后回到这次操作开始前的样子：不留半成品任务卡 / 航线 */
  function rollbackTo(taskCount: number, pointCount: number): void {
    tasks.value = tasks.value.slice(0, taskCount);
    taskPoints.value = taskPoints.value.slice(0, pointCount);
    allocation.value = null;
    const last = tasks.value[tasks.value.length - 1];
    activeTaskId.value = last?.id ?? null;
    plan.value = last?.plan ?? null;
    routeVersion.value += 1;
    planProgress.value = null;
    busy.value = '';
  }

  /**
   * 异步操作的空间守卫。
   *
   * 规划 / 分配要跑好几秒，这期间用户完全可能切到另一个对话。await 回来时如果
   * 直接写 `plan.value` / `tasks` / `pushMessage`，结果就会串到**新**对话里。
   * 所以每个异步流程开始时快照 spaceId，回来后先问 `isCurrent()`：
   * 不是就只把结果落回原对话（`session.*` 的 spaceId 参数），不碰当前界面。
   */
  function spaceGuard() {
    const session = useSessionStore();
    const id = session.current?.id ?? null;
    return {
      id,
      isCurrent: () => id !== null && (session.current?.id ?? null) === id,
    };
  }

  function selectedUavLonLat(): { lon: number; lat: number } | null {
    const fleet = useFleetStore();
    const uav = fleet.selectedUav;
    if (!uav) return null;
    return localToLonLat(uav.position.x, uav.position.y, fleet.frame);
  }

  /** 没指定起点时从有机可飞：当前选中机 → 任一架在队机 */
  function preferredStartLonLat(): { lon: number; lat: number } | null {
    const fleet = useFleetStore();
    const picked = selectedUavLonLat();
    if (picked) return picked;
    const fallback = fleet.uavs.find((u) => u.status !== 'offline') ?? fleet.uavs[0];
    if (!fallback) return null;
    return localToLonLat(fallback.position.x, fallback.position.y, fleet.frame);
  }

  function uavLonLat(id: string | null | undefined): { lon: number; lat: number } | null {
    if (!id) return null;
    const fleet = useFleetStore();
    const uav = fleet.uavs.find((u) => u.id === id);
    if (!uav) return null;
    return localToLonLat(uav.position.x, uav.position.y, fleet.frame);
  }

  function missionStart(id: string) {
    const start = uavLonLat(id);
    if (!start) throw new Error(`无法获取 ${id} 的起飞位置，请刷新机队并检查空域坐标`);
    return start;
  }

  /** 把 NL 解析出的任务压成一句短标题：优先用地名，去掉「起飞/抵达/任务」这类后缀 */
  function cleanNames(parsedTasks: Array<{ name: string; place?: string | null }>): string[] {
    return parsedTasks
      .map((item) =>
        String(item.place || item.name || '')
          .replace(/(起飞点|到达点|目的地|作业点|任务|起飞|抵达|到达|出发|降落|返航)$/g, '')
          .replace(/\s+/g, ' ')
          .trim(),
      )
      .filter(Boolean);
  }

  function summarize(parsedTasks: Array<{ name: string; place?: string | null }>, text: string): string {
    const names = cleanNames(parsedTasks);
    if (names.length >= 2) return `${names[0]} → ${names[names.length - 1]}`;
    if (names.length === 1) return names[0];
    return text.replace(/\s+/g, ' ').slice(0, 14);
  }

  /** 巡回任务的标题要把每个点都写出来，否则中间的点看不见 */
  function summarizeTour(parsedTasks: Array<{ name: string; place?: string | null }>, text: string): string {
    const names = cleanNames(parsedTasks);
    return names.length > 0 ? names.join(' → ') : text.replace(/\s+/g, ' ').slice(0, 14);
  }

  function addTask(input: Omit<MissionTask, 'id' | 'createdAt'>): MissionTask {
    const task: MissionTask = {
      ...input,
      id: `t-${Date.now().toString(36)}-${Math.random().toString(16).slice(2, 6)}`,
      createdAt: new Date().toISOString(),
    };
    tasks.value.push(task);
    return task;
  }

  function taskTitle(id: string | null): string {
    if (!id) return '';
    return tasks.value.find((t) => t.id === id)?.title ?? '';
  }

  /** 任务点载荷 → 任务卡上的载荷；用户没说过（0）就是 null，别把 0 当成"空载" */
  function payloadOf(task: ParsedTask | undefined): number | null {
    const weight = task?.payload_weight ?? 0;
    return weight > 0 ? weight : null;
  }

  /** 点选任务：高亮这条航线；默认仍保留其它航线可见 */
  async function selectTask(id: string, options?: { focus?: boolean }): Promise<void> {
    const task = tasks.value.find((t) => t.id === id);
    if (!task) return;
    activeTaskId.value = id;
    plan.value = task.plan;
    routeVersion.value += 1;
    draft.start = { ...task.start };
    draft.goal = { ...task.goal };
    draft.flightAltitude = task.alt;
    draft.algorithm = task.algorithm;

    if (task.uavId) {
      const fleet = useFleetStore();
      if (fleet.uavs.some((u) => u.id === task.uavId)) fleet.selectedUavId = task.uavId;
    }

    // 多条航线同时可见时，调用方传 focus:false，由它自己把视野拉给全部航线
    if (options?.focus !== false) {
      focus.value = {
        lon: (task.start.lon + task.goal.lon) / 2,
        lat: (task.start.lat + task.goal.lat) / 2,
        alt: Math.max(1200, task.route ? task.route.totalDistance * 0.9 : task.plan ? task.plan.plan.totalDistance * 1.4 : 2200),
        ts: Date.now(),
      };
    }

    // 单机巡回：整条航线（含返航）已经算好，直接展示，不再补算单段
    if (task.route) {
      plan.value = null;
      routeVersion.value += 1;
      const summary = `${task.title} · ${fmtDistance(task.route.totalDistance)} · ${task.route.waypointCount} 航点${task.route.returnHome ? ' · 含返航' : ''}`;
      setLastAction('航线规划', 'ok', summary);
      await persist();
      return;
    }

    if (task.plan) {
      // 卡片跟着当前显示的航线走，并把选择结果写回工程，重载后仍停在这一条
      setLastAction('航线规划', 'ok', `${task.title} · ${fmtDistance(task.plan.plan.totalDistance)} · ${task.plan.plan.waypointCount} 航点`);
      void persist();
      return;
    }

    // 首次点选：按需补一条航线，起点取执行该任务的无人机位置
    task.status = 'pending';
    const session = useSessionStore();
    const guard = spaceGuard();
    try {
      const start = uavLonLat(task.assignee ?? task.uavId) ?? preferredStartLonLat() ?? task.start;
      const result = await runPlan({ start, goal: task.goal, alt: task.alt, uavId: task.assignee ?? task.uavId, silent: true });
      // 补算期间切走了：航线已由 runPlan 落回原对话，别写当前任务卡
      if (!guard.isCurrent()) return;
      task.start = { ...start };
      task.plan = result;
      task.status = 'ready';
      if (activeTaskId.value === id) {
        plan.value = result;
        routeVersion.value += 1;
      }
      setLastAction('航线规划', 'ok', `${task.title} · ${fmtDistance(result.plan.totalDistance)} · ${result.plan.waypointCount} 航点`);
      await session.log({ action: '航线规划', status: 'ok', detail: `${task.title} 补算航线` });
      await persist();
    } catch (err) {
      // 补算被取消：任务卡回到「还没算」，不是失败
      if (isAborted(err)) {
        task.status = 'pending';
        return;
      }
      task.status = 'failed';
      const message = errorText(err);
      session.pushMessage('assistant', `「${task.title}」的航线没规划出来：${message}`, 'error');
    }
  }

  function altitudeFromText(text: string): number | null {
    const meter = text.match(/(\d+(?:\.\d+)?)\s*(?:米|m(?![a-z])|公尺)/i);
    if (meter) return Number(meter[1]);
    const height = text.match(/高度\s*[:：]?\s*(\d+(?:\.\d+)?)/);
    if (height) return Number(height[1]);
    return null;
  }

  /** 任务点的经纬度：优先地名库命中点，其次把局部米制坐标换算回来（用户手工点的点没有 poi） */
  function taskLonLat(task: ParsedTask): { lon: number; lat: number } | null {
    if (task.poi) return { lon: task.poi.lon, lat: task.poi.lat };
    const fleet = useFleetStore();
    return localToLonLat(task.position.x, task.position.y, fleet.frame);
  }

  /** 位置可用（有坐标、不是占位）的任务点，统一给规划/分配流程用 */
  function usableTasks(parsed: ParseResult): Array<{ task: ParsedTask; lon: number; lat: number }> {
    const out: Array<{ task: ParsedTask; lon: number; lat: number }> = [];
    for (const task of parsed.tasks) {
      if (task.coordinateMissing) continue;
      const pos = taskLonLat(task);
      if (!pos) continue;
      out.push({ task, lon: pos.lon, lat: pos.lat });
    }
    return out;
  }

  // ── 补点弹框 ────────────────────────────────────────────────
  let clarifySeq = 0;

  function makeRow(input: Partial<ClarifyRow> & { name: string; alt?: number | null }): ClarifyRow {
    clarifySeq += 1;
    return {
      key: `clarify-${clarifySeq}`,
      name: input.name,
      lon: input.lon ?? null,
      lat: input.lat ?? null,
      alt: input.alt ?? null,
      autoAlt: input.autoAlt ?? null,
      payload: input.payload ?? null,
      suggestions: input.suggestions ?? [],
      fromParse: input.fromParse ?? false,
    };
  }

  /** 解析成功时的行：位置按识别结果预填；高度只在解析明确给了 z 时才填，否则留空交给后端判定 */
  function rowsFromParse(parsed: ParseResult): ClarifyRow[] {
    const rows = parsed.tasks.map((task, i) => {
      const pos = taskLonLat(task);
      return makeRow({
        name: (task.place || task.name || `任务点${i + 1}`).trim(),
        lon: pos?.lon ?? null,
        lat: pos?.lat ?? null,
        alt: task.position.z > 0 ? clampAlt(task.position.z) : null,
        // 解析出载荷就预填，让用户看得见系统听懂了没有、也能改
        payload: task.payload_weight > 0 ? task.payload_weight : null,
        fromParse: Boolean(pos),
      });
    });
    return rows.length > 0 ? rows : [makeRow({ name: '任务点1', alt: null })];
  }

  /** 422 时的行：后端把整张任务点清单带回来了，没落地的点留空等用户点图 */
  function rowsFromClarify(tasks: ClarifyTaskInfo[]): ClarifyRow[] {
    if (tasks.length === 0) return [makeRow({ name: '任务点1', alt: null })];
    return tasks.map((task, i) => ({
      key: `clarify-422-${task.index}-${i}`,
      name: (task.place || task.name || `任务点${i + 1}`).trim(),
      lon: task.resolved ? task.lon : null,
      lat: task.resolved ? task.lat : null,
      alt: task.z > 0 ? clampAlt(task.z) : null,
      autoAlt: null,
      payload: task.payload_weight && task.payload_weight > 0 ? task.payload_weight : null,
      suggestions: task.suggestions ?? [],
      fromParse: task.resolved,
    }));
  }

  function openClarify(input: {
    instruction: string;
    rows: ClarifyRow[];
    reason: string;
    parsed: ParseResult | null;
  }) {
    clarify.open = true;
    clarify.instruction = input.instruction;
    clarify.rows = input.rows;
    clarify.reason = input.reason;
    clarify.parsed = input.parsed;
    clarify.pickingKey = null;
    clarify.error = '';
    clarify.submitting = false;

    // 先把自动高度算出来回显（有位置的行）
    void refreshAutoAlt();

    // 弹框靠左停靠，镜头挪到任务点中间，右侧地图正好能看到要确认的点
    const placed = input.rows.filter(
      (row): row is ClarifyRow & { lon: number; lat: number } => row.lon !== null && row.lat !== null,
    );
    if (placed.length > 0) {
      const lons = placed.map((row) => row.lon);
      const lats = placed.map((row) => row.lat);
      const minLon = Math.min(...lons);
      const maxLon = Math.max(...lons);
      const minLat = Math.min(...lats);
      const maxLat = Math.max(...lats);
      const spanM = Math.max(maxLon - minLon, maxLat - minLat) * 111_000;
      focus.value = {
        lon: (minLon + maxLon) / 2,
        lat: (minLat + maxLat) / 2,
        alt: Math.max(800, spanM * 2),
        ts: Date.now(),
      };
    }
  }

  function closeClarify() {
    clarify.open = false;
    clarify.rows = [];
    clarify.reason = '';
    clarify.pickingKey = null;
    clarify.error = '';
    clarify.parsed = null;
  }

  /**
   * 每行的「自动高度」：楼顶 + 10 m，空地 10 m（与后端 `_goal_z` 同口径）。
   * 只用来在弹框里**回显**——用户不改就仍传 0，最终高度由后端判定，
   * 免得前端这套估算和后端真值长期漂移。
   */
  async function refreshAutoAlt() {
    const fleet = useFleetStore();
    const modelId = fleet.modelId;
    await Promise.all(
      clarify.rows.map(async (row) => {
        if (row.lon === null || row.lat === null) {
          row.autoAlt = null;
          return;
        }
        try {
          const res = await nodeApi.clearance(modelId, row.lon, row.lat);
          // 后端算好的自动高度（楼内楼顶+10 / 空地周边楼高+10）；兜底用旧口径
          row.autoAlt =
            res.auto_alt_m ??
            (res.clearance_m > 0 ? Math.ceil(res.clearance_m + 10) : 10);
        } catch {
          row.autoAlt = null;
        }
      }),
    );
  }

  function clarifyAddRow() {
    const alt = clarify.rows[0]?.alt ?? null;
    clarify.rows.push(makeRow({ name: `任务点${clarify.rows.length + 1}`, alt }));
  }

  function clarifyRemoveRow(key: string) {
    if (clarify.rows.length <= 1) return;
    clarify.rows = clarify.rows.filter((row) => row.key !== key);
  }

  /** 点「地图选点」：弹框让位，下一次地图点击写回这一行 */
  function clarifyPick(key: string) {
    clarify.pickingKey = key;
    picking.value = 'task';
  }

  /** 地图点击回调（MapView 里 picking === 'task' 时调） */
  function clarifyApplyPoint(lon: number, lat: number) {
    const row = clarify.rows.find((item) => item.key === clarify.pickingKey);
    if (row) {
      row.lon = lon;
      row.lat = lat;
      row.fromParse = false;
    }
    clarify.pickingKey = null;
    picking.value = null;
    if (row) void refreshAutoAlt();
  }

  function clarifyCancelPick() {
    clarify.pickingKey = null;
    picking.value = null;
  }

  function clarifyCancel() {
    const session = useSessionStore();
    closeClarify();
    if (picking.value === 'task') picking.value = null;
    session.pushMessage(
      'assistant',
      '已取消，本次没有执行。需要的话把任务点位置或高度直接补在句子里（例：从布达拉宫飞往八廓街，高度 80 米）再发一次。',
      'info',
    );
  }

  /** 确认后的 coordinates：经纬度 → 局部米制；z=0 表示没指定高度（后端按建筑判定） */
  function clarifyLocations(rows: ClarifyRow[]) {
    const fleet = useFleetStore();
    return rows.map((row) => {
      const local = lonLatToLocal(row.lon as number, row.lat as number, fleet.frame);
      if (!local) throw new Error('空域模型未加载，无法把手填经纬度换算成局部坐标');
      return {
        x: local.x,
        y: local.y,
        z: row.alt === null ? 0 : clampAlt(row.alt),
        name: row.name.trim() || '任务点',
        // 用户确认/改过的载荷回传后端；没填就不带，让后端用模型解析值
        ...(row.payload !== null ? { payload_weight: row.payload } : {}),
      };
    });
  }

  /**
   * 用确认过的行覆盖解析结果：位置一律以用户确认的为准，
   * 因此 poi 置空、positionSource 记为 caller，规划时按 position 反算经纬度。
   */
  function patchParsed(parsed: ParseResult, locations: ReturnType<typeof clarifyLocations>): ParseResult {
    const tasks: ParsedTask[] = locations.map((loc, i) => {
      const base = parsed.tasks[i];
      return {
        id: base?.id ?? `manual-${Date.now().toString(36)}-${i}`,
        name: loc.name || base?.name || `任务${i + 1}`,
        place: base?.place ?? null,
        craft: base?.craft ?? null,
        poi: null,
        position: { x: loc.x, y: loc.y, z: loc.z },
        priority: base?.priority ?? 'medium',
        // 弹框里用户确认/改过的载荷优先，其次才是解析原值
        payload_weight: loc.payload_weight ?? base?.payload_weight ?? 0,
        required_uavs: base?.required_uavs,
        allowed_models: base?.allowed_models,
        required_sensors: base?.required_sensors,
        time_limit: base?.time_limit ?? null,
        positionSource: 'caller',
        coordinateMissing: false,
      };
    });
    return {
      ...parsed,
      tasks,
      request: {
        ...parsed.request,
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
      },
    };
  }

  async function clarifyConfirm() {
    const session = useSessionStore();
    const guard = spaceGuard();
    const rows = clarify.rows;
    if (rows.length === 0) return;

    const empty = rows.find((row) => row.lon === null || row.lat === null);
    if (empty) {
      clarify.error = `「${empty.name}」还没有位置：点「地图选点」在地图上点一下，或直接填经纬度`;
      return;
    }
    // 高度可以留空（= 交给后端按楼顶/空地判定）；填了就必须在飞行带内
    const badAlt = rows.find(
      (row) =>
        row.alt !== null &&
        (!Number.isFinite(row.alt) || row.alt < ALT_MIN_M || row.alt > ALT_MAX_M),
    );
    if (badAlt) {
      clarify.error = `「${badAlt.name}」的高度要在 ${ALT_MIN_M}–${ALT_MAX_M} m 之间（规划器真高带），或留空自动`;
      return;
    }

    clarify.submitting = true;
    clarify.error = '';
    busy.value = 'parse';
    const instruction = clarify.instruction;
    // 巡航高度：取用户填过的最高点；一个都没填就用当前巡航高度
    const given = rows.map((row) => row.alt).filter((v): v is number => v !== null);
    const alt = clampAlt(given.length > 0 ? Math.max(...given) : draft.flightAltitude);

    let parsed: ParseResult;
    const taskCount = tasks.value.length;
    const pointCount = taskPoints.value.length;
    try {
      const locations = clarifyLocations(rows);
      parsed = clarify.parsed
        ? patchParsed(clarify.parsed, locations)
        : await nodeApi.parseInstruction(instruction, { locations, signal: opSignal() });
    } catch (err) {
      if (isAborted(err)) {
        clarify.submitting = false;
        busy.value = '';
        clarify.error = '已取消';
        return;
      }
      // 补完还有没落地的点（模型这次识别的任务变多了等）：把新清单再摆回来
      const again = parseClarifyPayload(err);
      if (again) {
        clarify.rows = rowsFromClarify(again.tasks);
        clarify.reason = '还有任务点没落地，再确认一次';
        clarify.error = again.unrecognized.length
          ? `仍没认出：${again.unrecognized.join('、')}`
          : errorText(err);
      } else {
        clarify.error = errorText(err);
      }
      clarify.submitting = false;
      busy.value = '';
      return;
    }

    if (guard.isCurrent()) {
      parseResult.value = parsed;
      draft.flightAltitude = alt;
      closeClarify();
      clarify.submitting = false;
      busy.value = '';

      const chain = parsed.tasks.map((task, i) => `${i + 1}.${task.name}`).join(' ');
      // 载荷回显：让用户确认系统听懂了「送 7 公斤」没有，别等到落库才发现没生效
      const payloads = parsed.tasks.map((task) => task.payload_weight).filter((w) => w > 0);
      const payloadText = payloads.length > 0 ? `；载荷 ${payloads.join(' / ')} kg` : '';
      session.pushMessage(
        'assistant',
        `已按你确认的任务点执行：${chain}（巡航 ${alt} m；终点高度按楼顶/空地自动定${payloadText}）`,
        'info',
      );
    } else {
      // 确认期间切走了：弹框和状态归新对话，执行结果写回原对话
      clarify.submitting = false;
      busy.value = '';
      session.pushMessage(
        'assistant',
        `原对话的任务点已确认，正在继续规划（巡航 ${alt} m）。`,
        'info',
        undefined,
        guard.id,
      );
    }

    // 执行阶段单独兜：弹框已关，失败必须落到对话里，不能塞进看不到的 clarify.error
    try {
      await dispatchFlow(instruction, parsed, alt);
    } catch (err) {
      if (isAborted(err)) {
        if (guard.isCurrent()) {
          rollbackTo(taskCount, pointCount);
          session.pushMessage('assistant', '已取消：这次没有生成任何航线。', 'info');
        }
        return;
      }
      const message = errorText(err);
      session.pushMessage('assistant', message, 'error', undefined, guard.isCurrent() ? undefined : guard.id);
      if (guard.isCurrent()) setLastAction('任务执行', 'fail', message);
      await session.log({ action: '任务执行', status: 'fail', detail: message }, guard.id);
    }
  }

  async function persist() {
    const fleet = useFleetStore();
    const session = useSessionStore();
    if (!session.current) return;
    await session.saveState({
      modelId: fleet.modelId,
      selectedUavId: fleet.selectedUavId,
      draft: {
        start: draft.start,
        goal: draft.goal,
        flightAltitude: draft.flightAltitude,
        algorithm: draft.algorithm,
        allocationAlgorithm: draft.allocationAlgorithm,
        speed: draft.speed,
        searchMargin: draft.searchMargin,
      },
      lastPlan: plan.value
        ? {
            taskId: plan.value.plan.taskId,
            distance: plan.value.plan.totalDistance,
            duration: plan.value.plan.estimatedTime,
            waypoints: plan.value.plan.waypointCount,
          }
        : null,
      lastPlanResult: plan.value,
      lastAllocationResult: allocation.value,
      taskPoints: taskPoints.value,
      tasks: tasks.value,
      activeTaskId: activeTaskId.value,
      showAllRoutes: showAllRoutes.value,
      lastAllocation: allocation.value ? allocation.value.allocations : null,
      updatedAt: new Date().toISOString(),
    });
  }

  async function runPlan(overrides?: {
    start?: { lon: number; lat: number };
    goal?: { lon: number; lat: number };
    alt?: number;
    /** 终点指定高度；不传/≤0 = 交给后端按楼顶/空地判定 */
    goalAlt?: number;
    uavId?: string;
    silent?: boolean;
  }): Promise<PlanResult> {
    const fleet = useFleetStore();
    const session = useSessionStore();
    if (!fleet.model) throw new Error('空域模型未加载');

    const start = overrides?.start ?? draft.start;
    const goal = overrides?.goal ?? draft.goal;
    const alt = clampAlt(overrides?.alt ?? draft.flightAltitude);
    // selectedUavId 可能是空串（状态恢复/机队未加载），?? 兜不住，这里用 || 落到默认机
    const uavId = overrides?.uavId || fleet.selectedUavId || fleet.uavs[0]?.id || 'uav-01';
    const speed = fleet.uavs.find((u) => u.id === uavId)?.speed ?? draft.speed;
    const guard = spaceGuard();
    busy.value = 'plan';
    // 单条规划也可能跑几十秒：至少让用户看到"等了多久、还差多少"
    const approxM = Math.hypot((goal.lon - start.lon) * 96000, (goal.lat - start.lat) * 111000) * 2;
    beginPlanProgress([{ label: `${uavId} → ${draft.taskId || '航线'}`, distanceM: approxM }]);
    try {
      const result = await nodeApi.plan({
        modelId: fleet.modelId,
        uavId,
        taskId: draft.taskId,
        start: { ...start, alt },
        // 终点高度：调用方指定了就按指定的，没指定（或 ≤0）交给后端按建筑关系判定
        goal: { ...goal, alt: overrides?.goalAlt && overrides.goalAlt > 0 ? clampAlt(overrides.goalAlt) : 0 },
        flightAltitude: alt,
        searchMargin: draft.searchMargin,
        algorithm: draft.algorithm,
        speed,
      }, opSignal()).then(
        (r) => { markPlanDone(0, true); return r; },
        (err) => { markPlanDone(0, false); throw err; },
      );

      const detail = `${fmtDistance(result.plan.totalDistance)} · ${fmtDuration(result.plan.estimatedTime)} · ${result.plan.waypointCount} 航点`;

      // 用户已经切到别的对话：结果只落回原对话，不碰当前界面
      if (!guard.isCurrent()) {
        await session.saveRoute(`route-${result.plan.taskId || Date.now()}`, result, guard.id);
        await session.log({ action: '航线规划', status: 'ok', detail }, guard.id);
        if (!overrides?.silent) {
          session.pushMessage(
            'assistant',
            `航线已生成：${detail}，巡航高度 ${alt} m，算法 ${result.algorithm}。`,
            'plan',
            {
              distance: result.plan.totalDistance,
              duration: result.plan.estimatedTime,
              waypoints: result.plan.waypointCount,
              algorithm: result.algorithm,
            },
            guard.id,
          );
        }
        return result;
      }

      plan.value = result;
      routeVersion.value += 1;
      draft.start = { ...start };
      draft.goal = { ...goal };
      draft.flightAltitude = alt;
      focus.value = {
        lon: (start.lon + goal.lon) / 2,
        lat: (start.lat + goal.lat) / 2,
        alt: Math.max(1200, result.plan.totalDistance * 1.4),
        ts: Date.now(),
      };

      setLastAction('航线规划', 'ok', detail);
      await session.saveRoute(`route-${result.plan.taskId || Date.now()}`, result);
      await session.log({ action: '航线规划', status: 'ok', detail });
      await persist();

      if (!overrides?.silent) {
        session.pushMessage(
          'assistant',
          `航线已生成：${detail}，巡航高度 ${alt} m，算法 ${result.algorithm}。`,
          'plan',
          {
            distance: result.plan.totalDistance,
            duration: result.plan.estimatedTime,
            waypoints: result.plan.waypointCount,
            algorithm: result.algorithm,
          },
        );
      }
      return result;
    } catch (err) {
      // 取消不是失败：不记失败日志、不弹错误，交给上层统一回滚
      if (isAborted(err)) throw abortedError();
      const message = errorText(err);
      if (guard.isCurrent()) setLastAction('航线规划', 'fail', message);
      await session.log({ action: '航线规划', status: 'fail', detail: message }, guard.id);
      throw new Error(message);
    } finally {
      endPlanProgress();
      if (guard.isCurrent()) busy.value = '';
    }
  }

  async function runAllocation(req: {
    uavs: Uav[];
    params?: Record<string, unknown> | null;
    tasks: Array<{
      id: string;
      position: { x: number; y: number; z: number };
      priority: string;
      payload_weight: number;
      time_limit: number | null;
    }>;
    algorithm?: string;
    stations?: Array<{ id: string; position: { x: number; y: number; z: number }; power: number; slots: number }>;
    energy_strategy?: string;
    require_all_uavs?: boolean;
  }) {
    const session = useSessionStore();
    const guard = spaceGuard();
    busy.value = 'allocate';
    try {
      const result = await pythonApi.allocate(
        {
          uavs: req.uavs,
          tasks: req.tasks,
          algorithm: req.algorithm ?? draft.allocationAlgorithm,
          params: req.params,
          stations: req.stations ?? [],
          energy_strategy: req.energy_strategy ?? 'none',
          require_all_uavs: req.require_all_uavs ?? false,
        },
        opSignal(),
      );
      const detail = `${result.allocations.length} 条分配 · ${result.unassigned_tasks.length} 个未分配 · ${result.algorithm_used}`;
      if (!guard.isCurrent()) {
        // 切到别的对话了：分配结果不写当前界面，只记到原对话
        await session.log({ action: '任务分配', status: 'ok', detail }, guard.id);
        return result;
      }
      allocation.value = result;
      setLastAction('任务分配', 'ok', detail);
      await session.log({ action: '任务分配', status: 'ok', detail });
      await persist();
      return result;
    } catch (err) {
      if (isAborted(err)) throw abortedError();
      const message = errorText(err);
      if (guard.isCurrent()) setLastAction('任务分配', 'fail', message);
      await session.log({ action: '任务分配', status: 'fail', detail: message }, guard.id);
      throw new Error(message);
    } finally {
      endPlanProgress();
      if (guard.isCurrent()) busy.value = '';
    }
  }

  async function runAdaptability(payload: {
    uavs: Uav[];
    task: TaskPayload;
    engine?: 'mpnn' | 'rule';
    min_battery_reserve?: number;
  }) {
    const session = useSessionStore();
    const guard = spaceGuard();
    busy.value = 'adapt';
    try {
      const result = await pythonApi.batchAdaptability({
        engine: payload.engine,
        uavs: payload.uavs,
        task: payload.task,
        min_battery_reserve: payload.min_battery_reserve ?? 0.2,
      });
      const best = result.results.find((r) => r.uav_id === result.best_uav_id);
      const detail = best
        ? `最优 ${best.uav_id} · 适配分 ${(best.score * 100).toFixed(0)}%`
        : `已评估 ${result.results.length} 架`;
      if (!guard.isCurrent()) {
        await session.log({ action: '适配评估', status: 'ok', detail }, guard.id);
        return result;
      }
      adaptability.value = {
        engine: result.engine,
        results: result.results,
        best: result.best_uav_id,
      };
      setLastAction('适配评估', 'ok', detail);
      await session.log({ action: '适配评估', status: 'ok', detail });
      return result;
    } catch (err) {
      const message = errorText(err);
      if (guard.isCurrent()) setLastAction('适配评估', 'fail', message);
      await session.log({ action: '适配评估', status: 'fail', detail: message }, guard.id);
      throw new Error(message);
    } finally {
      endPlanProgress();
      if (guard.isCurrent()) busy.value = '';
    }
  }

  async function runRisk(payload: {
    uav: Uav;
    task: { id: string; position: { x: number; y: number; z: number }; priority: string; payload_weight: number; time_limit: number | null };
    weather_factor: number;
  }) {
    const session = useSessionStore();
    const guard = spaceGuard();
    busy.value = 'risk';
    try {
      const result = await pythonApi.assessRisk({
        uav: payload.uav,
        task: payload.task,
        weather_factor: payload.weather_factor,
      });
      const assessment = result.assessment;
      const detail = `${assessment.risk_level.toUpperCase()} · 综合 ${(assessment.overall_score * 100).toFixed(0)}% · ${result.pass_check ? '通过' : '未通过'}`;
      if (!guard.isCurrent()) {
        await session.log({ action: '风险评估', status: 'ok', detail }, guard.id);
        return result;
      }
      risk.value = result as unknown as Record<string, unknown>;
      setLastAction('风险评估', 'ok', detail);
      await session.log({ action: '风险评估', status: 'ok', detail });
      return result;
    } catch (err) {
      const message = errorText(err);
      if (guard.isCurrent()) setLastAction('风险评估', 'fail', message);
      await session.log({ action: '风险评估', status: 'fail', detail: message }, guard.id);
      throw new Error(message);
    } finally {
      endPlanProgress();
      if (guard.isCurrent()) busy.value = '';
    }
  }

  function taskFromDraft(payloadWeight = 2, priority = 'medium') {
    return {
      id: `task-${Date.now().toString(36)}`,
      position: toLocalPoint(draft.goal.lon, draft.goal.lat),
      priority,
      payload_weight: payloadWeight,
      time_limit: null,
    };
  }

  function toLocalPoint(lon: number, lat: number) {
    const fleet = useFleetStore();
    const local = lonLatToLocal(lon, lat, fleet.frame);
    if (!local) throw new Error('空域模型未加载');
    return { x: local.x, y: local.y, z: 0 };
  }

  async function queryClearance(lon: number, lat: number) {
    const fleet = useFleetStore();
    if (!fleet.modelId) return null;
    try {
      const result = await nodeApi.clearance(fleet.modelId, lon, lat);
      clearance.value = result;
      mapNotice.value = `${lon.toFixed(5)}, ${lat.toFixed(5)} · 净空 ${result.clearance_m.toFixed(1)} m`;
      return result;
    } catch {
      clearance.value = null;
      return null;
    }
  }

  /** 对话入口：解析 → 缺任务点位置/高度就弹框补 → 再走航线规划 / 任务分配 */
  async function sendInstruction(text: string) {
    const session = useSessionStore();
    const content = text.trim();
    if (!content || chatBusy.value) return;

    session.pushMessage('user', content);
    void session.updateTitle(content);

    if (!/(航|飞|规划|分配|派|调度|任务|架|米|高度|到|去)/.test(content)) {
      session.pushMessage(
        'assistant',
        '我可以做三件事：① 用一句话规划航线（例：从布达拉宫飞往八廓街，80 米）；② 识别任务并分配无人机（例：派三架无人机去大昭寺）；③ 在右侧打开工具面板，手动调适配、风险、监控接口。',
        'info',
      );
      return;
    }

    chatBusy.value = true;
    busy.value = 'parse';
    const guard = spaceGuard();
    // 取消后要回到这次操作开始前的样子，先记下任务卡 / 任务点数量
    const taskCount = tasks.value.length;
    const pointCount = taskPoints.value.length;
    try {
      // 先解析一次：三条流都要用它，单机巡回也要靠它判定
      const parsed = await nodeApi.parseInstruction(content, { signal: opSignal() });
      // 解析期间切走了：别把结果塞进新对话，只把提示写回原对话
      if (!guard.isCurrent()) {
        session.pushMessage(
          'assistant',
          '这条指令已在原对话里解析完成，切回去继续确认即可。',
          'info',
          undefined,
          guard.id,
        );
        return;
      }
      parseResult.value = parsed;
      busy.value = '';
      await handleParsed(content, parsed);
    } catch (err) {
      busy.value = '';
      // 用户点了取消：不是失败，回滚半成品并明确告诉他这次什么都没生成
      if (isAborted(err)) {
        if (guard.isCurrent()) {
          rollbackTo(taskCount, pointCount);
          session.pushMessage('assistant', '已取消：这次没有生成任何航线。', 'info');
        }
        return;
      }
      // 地名没落地：不是失败，而是「信息不全」——弹框让用户补位置（高度可留空自动）
      const payload = parseClarifyPayload(err);
      if (!guard.isCurrent()) {
        if (payload) {
          session.pushMessage(
            'assistant',
            `原对话里还有任务点没落地（${payload.unrecognized.join('、') || '任务点'}），切回去补位置。`,
            'info',
            undefined,
            guard.id,
          );
        }
        return;
      }
      if (payload) {
        openClarify({
          instruction: content,
          rows: rowsFromClarify(payload.tasks),
          reason: payload.unrecognized.length
            ? `没认出「${payload.unrecognized.join('、')}」在哪`
            : '有任务点没落到地图上',
          parsed: null,
        });
        session.pushMessage(
          'assistant',
          `没识别到「${payload.unrecognized.join('、') || '任务点'}」的具体位置。请在弹框里点图或填经纬度，高度可留空（留空则按楼顶/空地自动定）。`,
          'info',
        );
        return;
      }
      const message = errorText(err);
      session.pushMessage('assistant', message, 'error');
      setLastAction('任务解析', 'fail', message);
      void session.log({ action: '任务解析', status: 'fail', detail: message });
    } finally {
      if (guard.isCurrent()) chatBusy.value = false;
      busy.value = '';
    }
  }

  /**
   * 解析结果分流：位置或高度缺了先弹框确认，齐了直接执行。
   * 弹框里的高度**默认留空**，留空就由后端按「楼顶 + 10 m / 空地 10 m」判定；
   * 填了才当该点的指定高度。巡飞/编队不再把巡航高度塞给停靠点。
   */
  async function handleParsed(text: string, parsed: ParseResult) {
    const session = useSessionStore();
    const recognized = altitudeFromText(text) ?? parsed.altitude ?? null;
    const alt = clampAlt(recognized ?? draft.flightAltitude);
    const rows = rowsFromParse(parsed);

    const missingPos = rows.some((row) => row.lon === null || row.lat === null);
    const missingAlt = recognized === null;
    const noTask = parsed.tasks.length === 0;

    if (missingPos || missingAlt || noTask) {
      openClarify({
        instruction: text,
        rows,
        reason: noTask
          ? '这句话里没说清要去哪，请在地图上点出任务点'
          : missingPos
            ? '没识别到任务点位置，请在地图上点出或填经纬度'
            : `这句话里没说飞行高度（巡航默认 ${alt} m）。高度可留空——留空则按楼顶/空地自动定`,
        parsed,
      });
      const list = rows
        .map((row, i) => `${i + 1}. ${row.name}${row.lon === null ? '（位置待定）' : ''}`)
        .join('　');
      session.pushMessage(
        'assistant',
        noTask
          ? '这句话里没有可落地的任务点：请在弹框里点出位置，我再继续。'
          : missingPos
            ? `识别到 ${rows.length} 个任务点：${list}。还缺任务点位置，请在弹框里确认后执行。`
            : `识别到 ${rows.length} 个任务点：${list}。确认位置后执行；高度留空则由楼顶/空地自动定。`,
        'info',
      );
      return;
    }

    draft.flightAltitude = alt;
    await dispatchFlow(text, parsed, alt);
  }

  /** 走哪条流：多机编队 > 单机巡回 > 任务分配 > 航线规划 */
  async function dispatchFlow(text: string, parsed: ParseResult, alt: number) {
    const crafts = parsed.crafts ?? [];
    if (crafts.some((c) => c.tasks.length >= 2)) await fleetFlow(text, parsed, alt);
    else if (crafts.length > 0) await allocationFlow(text, parsed, alt);
    else if (parsed.singleCraftTour) await tourFlow(text, parsed, alt);
    else if (isDirectRoute(text, parsed.tasks)) await planFlow(text, parsed, alt);
    else await allocationFlow(text, parsed, alt);
  }

  async function planFlow(text: string, parsed: ParseResult, altOverride?: number) {
    const session = useSessionStore();
    const fleet = useFleetStore();

    const usable = usableTasks(parsed);

    if (usable.length !== 2) throw new Error('点对点规划需要明确的起点和终点');
    const start = { lon: usable[0].lon, lat: usable[0].lat };
    const last = usable[1];
    const goal = { lon: last.lon, lat: last.lat };

    const alt = clampAlt(altOverride ?? altitudeFromText(text) ?? draft.flightAltitude);
    const uavId = fleet.selectedUavId || fleet.uavs[0]?.id || 'uav-01';
    const guard = spaceGuard();
    // 用户给过终点高度就带上，没给由后端判定
    const route = await runPlan({
      start,
      goal,
      alt,
      goalAlt: last.task.position.z > 0 ? last.task.position.z : 0,
      silent: true,
    });

    // 已经切到别的对话：结果写回原对话，任务卡不进当前列表
    if (!guard.isCurrent()) {
      const detail = `${fmtDistance(route.plan.totalDistance)} · ${fmtDuration(route.plan.estimatedTime)} · ${route.plan.waypointCount} 航点`;
      await session.log({ action: '航线规划', status: 'ok', detail }, guard.id);
      session.pushMessage(
        'assistant',
        `【${summarize(usable.map((u) => u.task), text)}】航线已生成：${usable[0].task.name} → ${last.task.name}，巡航 ${route.flightAltitude ?? alt} m，${detail}。`,
        'plan',
        {
          distance: route.plan.totalDistance,
          duration: route.plan.estimatedTime,
          waypoints: route.plan.waypointCount,
          algorithm: route.algorithm,
        },
        guard.id,
      );
      return;
    }

    // 识别到的任务立刻进左侧「任务」栏，并成为当前显示的任务
    const task = addTask({
      title: summarize(usable.map((u) => u.task), text),
      kind: 'route',
      instruction: text,
      start: { ...start },
      goal: { ...goal },
      alt,
      uavId,
      algorithm: draft.algorithm,
      plan: route,
      assignee: uavId,
      status: 'ready',
      payload: payloadOf(last.task),
    });
    activeTaskId.value = task.id;
    await persist();

    const warnings = parsed.warnings.length > 0 ? `\n提示：${parsed.warnings.join('；')}` : '';
    session.pushMessage(
      'assistant',
      `【${task.title}】航线已生成：${usable[0].task.name} → ${last.task.name}，巡航 ${route.flightAltitude ?? alt} m，航程 ${fmtDistance(route.plan.totalDistance)}，预计 ${fmtDuration(route.plan.estimatedTime)}，${route.plan.waypointCount} 个航点。左侧任务栏点它可随时回看这条航线。${warnings}`,
      'plan',
      {
        taskId: task.id,
        distance: route.plan.totalDistance,
        duration: route.plan.estimatedTime,
        waypoints: route.plan.waypointCount,
        algorithm: route.algorithm,
      },
    );
  }

  /** 后端多点航线的返回 → store 里画的整条航线 */
  function toMissionRoute(
    result: PlanRouteResult,
    stops: Array<{ name: string; lon: number; lat: number }>,
  ): MissionRoute {
    const cleanWaypoints = (list: PlanRouteResult['waypoints']): RoutePoint[] =>
      list
        .filter((w) => w.lon !== null && w.lat !== null)
        .map((w) => ({ lon: w.lon as number, lat: w.lat as number, z: w.z }));

    return {
      stops: result.stops.map((s) => ({
        name: stops[s.index - 1]?.name ?? `停靠点 ${s.index}`,
        lon: s.lon,
        lat: s.lat,
      })),
      legs: result.legs.map((l) => ({
        kind: l.kind,
        from: { lon: l.from.lon, lat: l.from.lat },
        to: { lon: l.to.lon, lat: l.to.lat },
        distance: l.distance,
        duration: l.estimatedTime,
        waypoints: cleanWaypoints(l.waypoints),
      })),
      waypoints: cleanWaypoints(result.waypoints),
      totalDistance: result.totalDistance,
      estimatedTime: result.estimatedTime,
      waypointCount: result.waypointCount,
      altitude: result.flightAltitude ?? 0,
      returnHome: result.returnToStart,
      algorithm: result.algorithm,
    };
  }

  /** 单机巡回选机：按「起飞点 → 各点 →（返航）」总耗时最小的在队机 */
  /** 载荷档位：与 Node `pickFleetByCapability` / Python `selection_penalty` 同源 */
  function payloadTier(maxPayload: number, payload: number): number {
    const ratio = (maxPayload * 0.9) / Math.max(payload, 1e-6);
    return ratio <= 1.3 ? 0 : ratio <= 2.5 ? 1 : 2;
  }

  function pickTourUav(
    stops: Array<{ x: number; y: number }>,
    returnHome: boolean,
    totalPayload: number,
  ): Uav {
    const fleet = useFleetStore();
    const pool = fleet.uavs.filter((u) => u.status !== 'offline' && u.status !== 'maintenance');
    const candidates = pool.length > 0 ? pool : fleet.uavs;
    if (candidates.length === 0) throw new Error('机队里没有可用无人机');

    const distanceOf = (uav: Uav) => {
      let total = 0;
      let prev = { x: uav.position.x, y: uav.position.y };
      for (const stop of stops) {
        total += Math.hypot(stop.x - prev.x, stop.y - prev.y);
        prev = { x: stop.x, y: stop.y };
      }
      if (returnHome) total += Math.hypot(prev.x - uav.position.x, prev.y - uav.position.y);
      return total;
    };
    /** 先判「这趟飞得回来吗」，飞不回来的一律排在能飞的后面 */
    const canReach = (uav: Uav) => {
      const need = distanceOf(uav) * 0.1 + 0.1 * (uav.battery ?? 0);
      return need <= (uav.battery ?? 0);
    };
    const cost = (uav: Uav) => distanceOf(uav) / Math.max(1, uav.speed || draft.speed);

    // 同基站下所有机距离全等，cost 只由速度决定 → 会永远派最快的重载机。
    // 排序：能飞的 → 航时最短 → 载荷档位（避免大机小用）→ id
    let best = candidates[0];
    for (const uav of candidates.slice(1)) {
      const fa = canReach(uav);
      const fb = canReach(best);
      if (fa !== fb) {
        if (fa) best = uav;
        continue;
      }
      const c = cost(uav);
      const bc = cost(best);
      if (c < bc - 1e-9) {
        best = uav;
      } else if (Math.abs(c - bc) <= 1e-9) {
        const tier = payloadTier(uav.max_payload, totalPayload);
        const bestTier = payloadTier(best.max_payload, totalPayload);
        if (tier < bestTier || (tier === bestTier && uav.id < best.id)) best = uav;
      }
    }
    return best;
  }

  /**
   * 单机多点巡回：一句话说「一架机巡航 A、B、C」时的正确语义 ——
   * 同一架机按顺序飞完所有点，末尾按需返航，全程一条航线。
   * 不能交给分配器：CW/匈牙利会把三个点拆给多架机（用户看到的「两台无人机」）。
   */
  async function tourFlow(text: string, parsed: ParseResult, altOverride?: number) {
    const session = useSessionStore();
    const fleet = useFleetStore();
    const usable = usableTasks(parsed);
    if (usable.length < 2) throw new Error('单机巡回至少需要两个任务点，试试「派一架无人机巡航大昭寺、八廓街」。');
    if (!fleet.model) throw new Error('空域模型未加载');

    // 停靠点高度：用户填了就用，留空（0）交给后端按「楼顶 + 10 / 空地 10」判定
    const stops = usable.map(({ task, lon, lat }) => ({
      name: (task.place || task.name || '停靠点').split(/\s+/)[0],
      lon,
      lat,
      x: task.position.x,
      y: task.position.y,
      alt: task.position.z > 0 ? clampAlt(task.position.z) : 0,
    }));
    // 巡航高度单独算（高度切片 / 起点爬升用），不被"终点默认高度"带走
    const cruiseAlt = clampAlt(altOverride ?? altitudeFromText(text) ?? draft.flightAltitude);
    const returnHome = parsed.returnHome !== false;

    const assignee = pickTourUav(
      stops,
      returnHome,
      usable.reduce((sum, { task }) => sum + (task.payload_weight ?? 1), 0),
    );
    const start = missionStart(assignee.id);

    const guard = spaceGuard();
    busy.value = 'plan';
    try {
      const result = await nodeApi.planRoute({
        modelId: fleet.modelId,
        uavId: assignee.id,
        taskId: `tour-${Date.now().toString(36)}`,
        start: { ...start, alt: cruiseAlt },
        stops: stops.map((s) => ({ lon: s.lon, lat: s.lat, alt: s.alt })),
        returnToStart: returnHome,
        flightAltitude: cruiseAlt,
        searchMargin: draft.searchMargin,
        algorithm: draft.algorithm,
        speed: assignee.speed || draft.speed,
      }, opSignal());

      const route = toMissionRoute(result, stops);

      // 已经切到别的对话：整条巡飞航线只落回原对话，不建当前任务卡
      if (!guard.isCurrent()) {
        const detail = `${route.waypointCount} 航点 · ${route.legs.length} 段${route.returnHome ? '（含返航）' : ''}`;
        await session.saveRoute(`route-tour-${Date.now()}`, result, guard.id);
        await session.log({ action: '航线规划', status: 'ok', detail }, guard.id);
        session.pushMessage(
          'assistant',
          `【${summarizeTour(usable.map((u) => u.task), text)}】航线已生成：${route.stops
            .map((s, i) => `${i + 1}.${s.name}`)
            .join(' → ')}，巡航 ${cruiseAlt} m，${detail}。`,
          'plan',
          {
            distance: route.totalDistance,
            duration: route.estimatedTime,
            waypoints: route.waypointCount,
            algorithm: route.algorithm,
          },
          guard.id,
        );
        return;
      }

      const task = addTask({
        title: summarizeTour(usable.map((u) => u.task), text),
        kind: 'route',
        instruction: text,
        start: { ...start },
        goal: { lon: stops[stops.length - 1].lon, lat: stops[stops.length - 1].lat },
        alt: cruiseAlt,
        uavId: assignee.id,
        algorithm: draft.algorithm,
        plan: null,
        route,
        assignee: assignee.id,
        status: 'ready',
        payload: payloadOf(usable[usable.length - 1]?.task),
      });

      // 巡航航线自带停靠点标注，清掉上一轮的分配点；分配结果也清掉，免得「已分配 3 条」误导
      taskPoints.value = [];
      allocation.value = null;
      plan.value = null;
      activeTaskId.value = task.id;
      routeVersion.value += 1;
      draft.start = { ...start };
      draft.goal = { ...task.goal };
      draft.flightAltitude = cruiseAlt;

      const lons = stops.map((s) => s.lon);
      const lats = stops.map((s) => s.lat);
      focus.value = {
        lon: (Math.min(...lons) + Math.max(...lons)) / 2,
        lat: (Math.min(...lats) + Math.max(...lats)) / 2,
        alt: Math.max(1400, route.totalDistance * 0.8),
        ts: Date.now(),
      };

      // 停靠点高度以后端判定结果为准（楼内 → 楼顶+10、空地 → 10），
      // 不再回显前端请求里那个 0；取该段航点末点的 z
      const goLegs = route.legs.filter((l) => l.kind === 'go');
      const stopAlt = (i: number) => {
        const leg = goLegs[i];
        const z = leg?.waypoints[leg.waypoints.length - 1]?.z;
        return Math.round(z ?? cruiseAlt);
      };
      const chain = `${stops.map((s, i) => `${i + 1}.${s.name}(${stopAlt(i)}m)`).join(' → ')}${route.returnHome ? ' → 返航' : ''}`;
      const detail = `${route.waypointCount} 航点 · ${route.legs.length} 段${route.returnHome ? '（含返航）' : ''}`;
      setLastAction('航线规划', 'ok', `${task.title} · ${fmtDistance(route.totalDistance)} · ${detail}`);
      await session.log({ action: '航线规划', status: 'ok', detail: `${task.title} ${detail}` });
      await persist();

      const warnings = parsed.warnings.length > 0 ? `\n提示：${parsed.warnings.join('；')}` : '';
      session.pushMessage(
        'assistant',
        `【${task.title}】由 1 架 ${assignee.id} 依次飞：${chain}。\n总航程 ${fmtDistance(route.totalDistance)}，预计 ${fmtDuration(route.estimatedTime)}，${route.waypointCount} 个航点，巡航 ${cruiseAlt} m，算法 ${route.algorithm}。${warnings}`,
        'plan',
        {
          distance: route.totalDistance,
          duration: route.estimatedTime,
          waypoints: route.waypointCount,
          algorithm: route.algorithm,
        },
      );
    } catch (err) {
      if (isAborted(err)) throw abortedError();
      const message = errorText(err);
      if (guard.isCurrent()) setLastAction('航线规划', 'fail', message);
      await session.log({ action: '航线规划', status: 'fail', detail: message }, guard.id);
      throw new Error(message);
    } finally {
      endPlanProgress();
      if (guard.isCurrent()) busy.value = '';
    }
  }

  /**
   * 多机编队：后端已按「哪架飞哪些点」锁定，这里逐架规划一条航线。
   * 与单机巡回的区别：同时有多架在飞，不能合成一条航线，也不能交给分配器换机。
   */
  async function fleetFlow(text: string, parsed: ParseResult, altOverride?: number) {
    const session = useSessionStore();
    const fleet = useFleetStore();
    const crafts = parsed.crafts ?? [];
    const usable = usableTasks(parsed);
    if (crafts.length === 0 || usable.length === 0) throw new Error('没识别到可执行的编队任务点');
    if (!fleet.model) throw new Error('空域模型未加载');

    const byTaskId = new Map(usable.map((u) => [u.task.id, u]));
    const alt = clampAlt(altOverride ?? altitudeFromText(text) ?? draft.flightAltitude);

    const guard = spaceGuard();
    busy.value = 'plan';
    const created: MissionTask[] = [];
    const lines: string[] = [];

    // 逐条规划进度：先按几何距离预估每条耗时（含返航），循环里实时更新
    beginPlanProgress(
      crafts.map((craft) => {
        const items = craft.tasks
          .map((t) => byTaskId.get(t.id))
          .filter((v): v is { task: ParsedTask; lon: number; lat: number } => Boolean(v));
        const assigneeId = craft.uavId || fleet.selectedUavId || fleet.uavs[0]?.id || 'uav-01';
        const home = fleet.uavs.find((u) => u.id === assigneeId)?.position ?? { x: 0, y: 0 };
        let distance = 0;
        let prev = { x: home.x, y: home.y };
        for (const it of items) {
          distance += Math.hypot(it.task.position.x - prev.x, it.task.position.y - prev.y);
          prev = it.task.position;
        }
        if (craft.returnHome !== false && items.length > 0) {
          distance += Math.hypot(prev.x - home.x, prev.y - home.y);
        }
        const head = items[0]?.task.place || items[0]?.task.name || '任务点';
        return {
          label: `${assigneeId} → ${head}${items.length > 1 ? ` 等 ${items.length} 点` : ''}`,
          distanceM: distance,
        };
      }),
    );
    const boxes: Array<{ lon: number; lat: number }> = [];
    let sumDistance = 0;
    let sumDuration = 0;
    let sumWaypoints = 0;

    try {
      for (let ci = 0; ci < crafts.length; ci += 1) {
        const craft = crafts[ci];
        const items = craft.tasks
          .map((t) => byTaskId.get(t.id))
          .filter((v): v is { task: ParsedTask; lon: number; lat: number } => Boolean(v));
        if (items.length === 0) continue;

        // 与 tourFlow 同口径：填了就按填的高度，留空交给后端判定
        const stops = items.map(({ task, lon, lat }) => ({
          name: (task.place || task.name || '停靠点').split(/\s+/)[0],
          lon,
          lat,
          x: task.position.x,
          y: task.position.y,
          alt: task.position.z > 0 ? clampAlt(task.position.z) : 0,
        }));
        const cruiseAlt = alt;
        const assigneeId = craft.uavId || fleet.selectedUavId || fleet.uavs[0]?.id || 'uav-01';
        const start = missionStart(assigneeId);
        const returnHome = craft.returnHome !== false;

        markPlanRunning(ci);
        const result = await nodeApi.planRoute({
          modelId: fleet.modelId,
          uavId: assigneeId,
          taskId: `fleet-${Date.now().toString(36)}-${craft.index}`,
          start: { ...start, alt: cruiseAlt },
          stops: stops.map((s) => ({ lon: s.lon, lat: s.lat, alt: s.alt })),
          returnToStart: returnHome,
          flightAltitude: cruiseAlt,
          searchMargin: draft.searchMargin,
          algorithm: draft.algorithm,
          speed: fleet.uavs.find((u) => u.id === assigneeId)?.speed || draft.speed,
        }, opSignal()).then(
          (r) => { markPlanDone(ci, true); return r; },
          (err) => { markPlanDone(ci, false); throw err; },
        );

        const route = toMissionRoute(result, stops);

        // 已经切到别的对话：这段结果落回原对话，剩下的机不再继续规划
        if (!guard.isCurrent()) {
          await session.saveRoute(`route-fleet-${Date.now()}`, result, guard.id);
          await session.log(
            { action: '航线规划', status: 'ok', detail: `${assigneeId} 航线已生成` },
            guard.id,
          );
          session.pushMessage(
            'assistant',
            `【${assigneeId}】航线已生成：${fmtDistance(route.totalDistance)} · ${route.waypointCount} 航点（其余机未继续规划，切回后重新发指令即可）。`,
            'plan',
            {
              distance: route.totalDistance,
              duration: route.estimatedTime,
              waypoints: route.waypointCount,
              algorithm: route.algorithm,
            },
            guard.id,
          );
          return;
        }

        const task = addTask({
          title: `${assigneeId}：${summarizeTour(items.map((u) => u.task), text)}`,
          kind: 'route',
          instruction: text,
          start: { ...start },
          goal: { lon: stops[stops.length - 1].lon, lat: stops[stops.length - 1].lat },
          alt: cruiseAlt,
          uavId: assigneeId,
          algorithm: draft.algorithm,
          plan: null,
          route,
          assignee: assigneeId,
          status: 'ready',
          payload: payloadOf(items[items.length - 1]?.task),
        });
        created.push(task);
        boxes.push(...stops.map((s) => ({ lon: s.lon, lat: s.lat })));
        sumDistance += route.totalDistance;
        sumDuration += route.estimatedTime;
        sumWaypoints += route.waypointCount;

        // 停靠点高度以后端判定结果为准（填了才回显填的值），取该段航点末点 z
        const goLegs = route.legs.filter((l) => l.kind === 'go');
        const stopAlt = (i: number) => {
          const leg = goLegs[i];
          const z = leg?.waypoints[leg.waypoints.length - 1]?.z;
          return Math.round(z ?? cruiseAlt);
        };
        const chain = `${stops.map((s, i) => `${i + 1}.${s.name}(${stopAlt(i)}m)`).join(' → ')}${
          route.returnHome ? ' → 返航' : ''
        }`;
        lines.push(
          `${lines.length + 1}. ${assigneeId}：${chain}｜${fmtDistance(route.totalDistance)} · ${fmtDuration(route.estimatedTime)} · ${route.waypointCount} 航点`,
        );
      }

      if (created.length === 0) throw new Error('编队里没有可规划的航段');

      // 编队占满整张图：清掉上一轮的分配点与单条航线，避免「已分配 N 条」误导
      taskPoints.value = [];
      allocation.value = null;
      plan.value = null;
      activeTaskId.value = created[0].id;
      routeVersion.value += 1;
      draft.start = { ...created[0].start };
      draft.goal = { ...created[0].goal };
      draft.flightAltitude = Math.max(...created.map((t) => t.alt));

      const lons = boxes.map((b) => b.lon);
      const lats = boxes.map((b) => b.lat);
      focus.value = {
        lon: (Math.min(...lons) + Math.max(...lons)) / 2,
        lat: (Math.min(...lats) + Math.max(...lats)) / 2,
        alt: Math.max(1400, sumDistance * 0.8),
        ts: Date.now(),
      };

      setLastAction('航线规划', 'ok', `${created.length} 架编队 · ${fmtDistance(sumDistance)}`);
      await session.log({
        action: '航线规划',
        status: 'ok',
        detail: `${created.length} 架编队 · ${fmtDistance(sumDistance)}`,
      });
      await persist();

      const warnings = parsed.warnings.length > 0 ? `\n提示：${parsed.warnings.join('；')}` : '';
      session.pushMessage(
        'assistant',
        `【${created.length} 架编队】已按你的指派分头执行：\n${lines.join('\n')}\n合计 ${fmtDistance(sumDistance)} · 预计 ${fmtDuration(sumDuration)} · ${sumWaypoints} 航点。左侧任务栏每架一条，点开看各自航线。${warnings}`,
        'plan',
        {
          distance: sumDistance,
          duration: sumDuration,
          waypoints: sumWaypoints,
          algorithm: draft.algorithm,
        },
      );
    } catch (err) {
      if (isAborted(err)) throw abortedError();
      const message = errorText(err);
      if (guard.isCurrent()) setLastAction('航线规划', 'fail', message);
      await session.log({ action: '航线规划', status: 'fail', detail: message }, guard.id);
      throw new Error(message);
    } finally {
      endPlanProgress();
      if (guard.isCurrent()) busy.value = '';
    }
  }

  async function allocationFlow(text: string, parsed: ParseResult, altOverride?: number) {
    const session = useSessionStore();
    const fleet = useFleetStore();
    const guard = spaceGuard();

    const usable = usableTasks(parsed);
    if (usable.length === 0) {
      throw new Error('没识别到任务地点，试试「派三架无人机去大昭寺」。');
    }

    taskPoints.value = usable.map(({ task, lon, lat }) => ({
      id: task.id,
      name: task.name,
      lon,
      lat,
      priority: task.priority,
    }));
    focus.value = { lon: usable[0].lon, lat: usable[0].lat, alt: 2600, ts: Date.now() };

    // 自动模式沿用 Node 识别的一对一或多任务约束。
    const explicitAlgorithm = /(匈牙利|拍卖|蚁群|差分|hungarian|auction|\bcw\b|\bde\b)/i.test(text);
    const algorithm = explicitAlgorithm || draft.allocationAlgorithm === 'auto'
      ? parsed.request.algorithm : draft.allocationAlgorithm;

    // 用户点名了「哪架飞哪些点」：直接按后端的锁定结果记账，不再让分配器换机
    const mpnn = ['auto', 'mpnn_hungarian', 'mpnn_multi'].includes(algorithm);
    const locked = parsed.crafts && parsed.crafts.length > 0 ? parsed.crafts : null;
    const result: AllocationResult = locked
      ? {
          allocations: locked.flatMap((c) =>
            c.tasks.map((t) => ({ uav_id: c.uavId, task_id: t.id, estimated_cost: t.cost })),
          ),
          unassigned_tasks: [],
          algorithm_used: 'locked',
          recharge_plans: [],
        }
      : await runAllocation({
          uavs: (mpnn ? parsed.request.uavs : parsed.request.uavs.slice(0, parsed.fleetSize)) as unknown as Uav[],
          params: mpnn ? parsed.request.params : undefined,
          tasks: parsed.request.tasks,
          algorithm,
          stations: parsed.request.stations,
          energy_strategy: parsed.request.energy_strategy,
          // 用户说了"派 N 架"：N 架都要出勤。cw/de 会把多点串给同一架、
          // 让其它机闲置，看起来像"只派了两架"。
          require_all_uavs: parsed.uavCount != null,
        });

    // 已经切到别的对话：分配结果只记回原对话，不建当前任务卡
    if (!guard.isCurrent()) {
      const detail = `${result.allocations.length} 条分配 · ${result.unassigned_tasks.length} 个未分配 · ${result.algorithm_used}`;
      await session.log({ action: '任务分配', status: 'ok', detail }, guard.id);
      session.pushMessage(
        'assistant',
        `分配已完成：${detail}。切回原对话可查看各任务航线。`,
        'allocate',
        {
          allocations: result.allocations.length,
          unassigned: result.unassigned_tasks.length,
          algorithm: result.algorithm_used,
        },
        guard.id,
      );
      return;
    }

    if (locked) {
      allocation.value = result;
      setLastAction('任务分配', 'ok', `按指派锁定 ${result.allocations.length} 条`);
      await session.log({
        action: '任务分配',
        status: 'ok',
        detail: `按指派锁定 ${result.allocations.length} 条（${locked.length} 架）`,
      });
      await persist();
    }

    // 投送只是过程：交付物是「每架机一条完整航线（去 + 返）」。
    // 按架次逐条规划，单条失败只标记该架次，不拖垮其它架。
    const usableById = new Map(usable.map((u) => [u.task.id, u]));
    const stopOf = (u: { task: ParsedTask; lon: number; lat: number }) => ({
      name: (u.task.place || u.task.name || '停靠点').split(/\s+/)[0],
      lon: u.lon,
      lat: u.lat,
      x: u.task.position.x,
      y: u.task.position.y,
      alt: u.task.position.z > 0 ? clampAlt(u.task.position.z) : 0,
    });

    // 架次优先用后端 sorties；老后端 / 锁定指派时按 allocations 归组
    const sorties: Array<{ uav_id: string; task_ids: string[] }> = locked
      ? locked.map((c) => ({ uav_id: c.uavId, task_ids: c.tasks.map((t) => t.id) }))
      : result.sorties?.length
        ? result.sorties.map((s) => ({ uav_id: s.uav_id, task_ids: s.task_ids }))
        : result.allocations.reduce<Array<{ uav_id: string; task_ids: string[] }>>((acc, a) => {
            const hit = acc.find((s) => s.uav_id === a.uav_id);
            if (hit) hit.task_ids.push(a.task_id);
            else acc.push({ uav_id: a.uav_id, task_ids: [a.task_id] });
            return acc;
          }, []);

    const groupOf = (s: { task_ids: string[] }) =>
      s.task_ids
        .map((id) => usableById.get(id))
        .filter((v): v is { task: ParsedTask; lon: number; lat: number } => Boolean(v));

    beginPlanProgress(
      sorties.map((s) => {
        const items = groupOf(s);
        const home = fleet.uavs.find((u) => u.id === s.uav_id)?.position ?? { x: 0, y: 0 };
        let distance = 0;
        let prev = { x: home.x, y: home.y };
        for (const it of items) {
          distance += Math.hypot(it.task.position.x - prev.x, it.task.position.y - prev.y);
          prev = it.task.position;
        }
        if (items.length > 0) distance += Math.hypot(prev.x - home.x, prev.y - home.y);
        return {
          label: `${s.uav_id} → ${items.map((i) => i.task.name).join('、') || '无任务'}`,
          distanceM: distance,
        };
      }),
    );

    const created: MissionTask[] = [];
    const planned: string[] = [];
    const failures: string[] = [];

    for (let i = 0; i < sorties.length; i += 1) {
      const s = sorties[i];
      const items = groupOf(s);
      if (items.length === 0) {
        markPlanDone(i, false);
        continue;
      }
      const alt = clampAlt(altOverride ?? items[0].task.position.z ?? draft.flightAltitude);
      const stops = items.map(stopOf);
      const title = `${s.uav_id}：${items.map((x) => x.task.name).join(' → ')}`;
      markPlanRunning(i);
      let start: { lon: number; lat: number } | null = null;
      try {
        start = missionStart(s.uav_id);
        const res = await nodeApi.planRoute({
          modelId: fleet.modelId,
          uavId: s.uav_id,
          taskId: `alloc-${Date.now().toString(36)}-${i}`,
          start: { ...start, alt },
          stops: stops.map((x) => ({ lon: x.lon, lat: x.lat, alt: x.alt })),
          returnToStart: true, // 投送按「必返航」口径
          flightAltitude: alt,
          searchMargin: draft.searchMargin,
          algorithm: draft.algorithm,
          speed: fleet.uavs.find((u) => u.id === s.uav_id)?.speed || draft.speed,
        }, opSignal());
        const route = toMissionRoute(res, stops);
        markPlanDone(i, true);
        created.push(
          addTask({
            title,
            kind: 'route',
            instruction: text,
            start: { ...start },
            goal: { lon: stops[stops.length - 1].lon, lat: stops[stops.length - 1].lat },
            alt,
            uavId: s.uav_id,
            algorithm: draft.algorithm,
            plan: null,
            route,
            assignee: s.uav_id,
            status: 'ready',
            payload: payloadOf(items[items.length - 1]?.task),
          }),
        );
        planned.push(
          `${s.uav_id} 从起飞点出发 → ${items.map((x) => x.task.name).join(' → ')} → 返航｜${fmtDistance(route.totalDistance)} · ${route.waypointCount} 航点`,
        );
      } catch (err) {
        // 取消：直接抛出去，由上层统一回滚——不能记成"这一架未规划"
        if (isAborted(err)) throw abortedError();
        markPlanDone(i, false);
        failures.push(`${s.uav_id} → ${items.map((x) => x.task.name).join(' → ')}：${errorText(err)}`);
        created.push(
          addTask({
            title: `${title}（未规划）`,
            kind: 'route',
            instruction: text,
            start: { ...(start ?? preferredStartLonLat() ?? { ...draft.start }) },
            goal: { lon: stops[stops.length - 1].lon, lat: stops[stops.length - 1].lat },
            alt,
            uavId: s.uav_id,
            algorithm: draft.algorithm,
            plan: null,
            assignee: s.uav_id,
            status: 'failed',
          }),
        );
      }
    }
    endPlanProgress();

    // 任务 id → 任务名：未分配列表绝不能把 nl-xxxx 这种内部 id 甩给用户，
    // 他要的是「拉萨站没派出去」，不是一串哈希。
    const nameOfTask = (tid: string) => {
      const hit = usableById.get(tid);
      const name = hit?.task.place || hit?.task.name;
      return name ? name.split(/\s+/)[0] : tid;
    };

    const unassigned =
      result.unassigned_tasks.length > 0
        ? `\n未分配任务：${result.unassigned_tasks.map(nameOfTask).join('、')}`
        : '';
    // 后端给了逐条原因（电量不足/载荷余量不足/运力不足），要原样透给用户，
    // 不能只说"未分配"——用户需要知道是换机、换点还是加机才能解决。
    // 注意别硬截断成两条又不说明：后端是按**全部机型**逐架给的原因，
    // 只列两架会让用户以为"其余 8 架明明有电"。
    const reasons = result.unassigned_reasons ?? {};
    const fleetTotal = parsed.request.uavs.length;
    const reasonText =
      Object.entries(reasons).length > 0
        ? `\n原因：\n${Object.entries(reasons)
            .map(([tid, why]) => {
              const head = why.slice(0, 2).join('；');
              const rest = why.length - 2;
              // 逐架原因条数 = 全部机型都不行；少于总数则是有可行机被占满
              const allInfeasible = why.length >= fleetTotal;
              const tail =
                rest > 0
                  ? `（另有 ${rest} 架${allInfeasible ? '同样不可行，缺口更大' : '未列出'}）`
                  : '';
              return `  ${nameOfTask(tid)}：${head}${tail}`;
            })
            .join('\n')}`
        : '';
    const algoText =
      result.algorithm_used === 'locked' ? '按你的指派锁定（不重新选机）' : result.algorithm_used;

    // ── 结果解释：只陈述事实，不粉饰 ────────────────────────
    // ① 多架飞同一条航线（「两架去大昭寺」）：用户点名多架去同一个点时这是
    //    并行 / 冗余，不是系统重复派单——不说清楚会被当成 bug。
    const uavsByStops = new Map<string, string[]>();
    for (const s of sorties) {
      const names = groupOf(s).map((u) => stopOf(u).name);
      if (names.length === 0) continue;
      const key = names.join(' → ');
      uavsByStops.set(key, [...(uavsByStops.get(key) ?? []), s.uav_id]);
    }
    const duplicateNotes = [...uavsByStops.entries()]
      .filter(([, uavs]) => uavs.length > 1)
      .map(
        ([key, uavs]) =>
          `${uavs.join('、')} 飞的是同一条航线（${key}）：按你的指派并行执行，不是重复派单。`,
      );

    // ② 各架航程悬殊（2 机 3 点实测 8.47 km vs 2.10 km）：分配器按**总航程最短**
    //    选方案，不做里程均衡——不说清楚用户会以为分错了。
    const flown = created
      .filter((t) => t.route)
      .map((t) => ({ uav: t.uavId, distance: t.route!.totalDistance }));
    let imbalanceNote = '';
    if (flown.length >= 2) {
      const sorted = [...flown].sort((a, b) => b.distance - a.distance);
      const longest = sorted[0];
      const shortest = sorted[sorted.length - 1];
      if (shortest.distance > 0 && longest.distance / shortest.distance >= 2) {
        imbalanceNote =
          `各架航程不均：${longest.uav} ${fmtDistance(longest.distance)}，` +
          `${shortest.uav} ${fmtDistance(shortest.distance)} —— ` +
          '分配器按总航程最短选方案，不做里程均衡。';
      }
    }
    const notes = [...duplicateNotes, ...(imbalanceNote ? [imbalanceNote] : [])];

    const mentioned = parsed.uavCount ?? null;
    const deployed = new Set(sorties.map(s => s.uav_id)).size;
    if (mentioned !== null && mentioned > deployed) {
      const slots = parsed.request.tasks.reduce((sum, t) => sum + (t.required_uavs ?? 1), 0);
      const explanation = slots < mentioned
        ? `任务只需要 ${slots} 个出勤名额。`
        : `本次方案未满足出勤数量，请检查可用机型、设备、载荷、电量和时限。`;
      notes.push(`要求派出 ${mentioned} 架，方案安排了 ${deployed} 架。${explanation}`);
    }

    // 解析阶段的提示（idle 机不够、点名架数没落实等）以前在这条分支里被丢掉了，
    // 用户只看到结果、看不到为什么少了机。
    const parseWarnings =
      parsed.warnings.length > 0 ? `\n提示：${parsed.warnings.join('；')}` : '';

    // 区分「用户要求的点数」与「实际分出去的点数」：原来写成「4 个点」会把
    // 3 个未分配的点也算进去，读起来像四个都投完了。
    const assignedCount = new Set(result.allocations.map(a => a.task_id)).size;
    const unassignedCount = result.unassigned_tasks.length;
    const countText =
      unassignedCount > 0
        ? `${assignedCount} 个点（另有 ${unassignedCount} 个点无法分配）`
        : `${assignedCount} 个点`;
    session.pushMessage(
      'assistant',
      `已生成方案：${deployed} 架机、${countText}，${algoText}。\n` +
        (planned.length > 0 ? `已生成航线：\n${planned.join('\n')}` : '没有生成任何航线。') +
        (failures.length > 0 ? `\n未规划：\n${failures.join('\n')}` : '') +
        (notes.length > 0 ? `\n${notes.join('\n')}` : '') +
        unassigned +
        reasonText +
        parseWarnings +
        '\n左侧每条都是一整条航线（含返航），点开即可查看。' +
        '\n注意：当前只生成了方案，无人机尚未下发执行。',
      'allocate',
      // allocations 报**架次**而不是点数：2 架机串 3 个点时报 3 会和实际航线条数对不上
      { allocations: sorties.length, unassigned: unassignedCount, algorithm: result.algorithm_used },
    );
    void fleet.loadUavs();

    // 默认高亮第一条；多条航线同时可见，视野拉给全部，避免"派三架只看到一条线"
    if (created.length > 0) {
      const all = showAllRoutes.value && created.length > 1;
      await selectTask(created[0].id, { focus: !all });
      if (all) fitTasks(created);
    }
  }

  function restore(state: Record<string, unknown> | null) {
    if (!state) return;
    const savedDraft = state.draft as Partial<typeof draft> | undefined;
    if (savedDraft) {
      if (savedDraft.start) draft.start = savedDraft.start;
      if (savedDraft.goal) draft.goal = savedDraft.goal;
      if (savedDraft.flightAltitude) draft.flightAltitude = savedDraft.flightAltitude;
      if (savedDraft.algorithm) draft.algorithm = savedDraft.algorithm;
      // 旧版本会把上次选的分配算法存进 draft，一旦选过 de 就静默沿用。
      // 现在算法由系统自动选，忽略历史值（也不清理，避免误删其他草稿字段）。
      if (savedDraft.speed) draft.speed = savedDraft.speed;
      if (savedDraft.searchMargin) draft.searchMargin = savedDraft.searchMargin;
    }
    const savedPlan = state.lastPlan as Record<string, unknown> | null;
    if (savedPlan) {
      lastAction.value = {
        title: '航线规划',
        status: 'ok',
        detail: `${fmtDistance(Number(savedPlan.distance))} · ${fmtDuration(Number(savedPlan.duration))}`,
        ts: String(state.updatedAt ?? new Date().toISOString()),
      };
    }
    if (state.lastPlanResult) {
      plan.value = state.lastPlanResult as PlanResult;
      routeVersion.value += 1;
    }
    if (state.lastAllocationResult) {
      allocation.value = state.lastAllocationResult as AllocationResult;
    }
    if (Array.isArray(state.taskPoints)) {
      taskPoints.value = state.taskPoints as TaskPoint[];
    }
    if (Array.isArray(state.tasks)) {
      tasks.value = state.tasks as MissionTask[];
      const active = (state.activeTaskId as string | null) ?? tasks.value[tasks.value.length - 1]?.id ?? null;
      activeTaskId.value = active;
      const current = tasks.value.find((t) => t.id === active);
      plan.value = current?.plan ?? null;
      routeVersion.value += 1;
    }
    if (typeof state.showAllRoutes === 'boolean') {
      showAllRoutes.value = state.showAllRoutes;
    }
  }

  function clearAll() {
    plan.value = null;
    allocation.value = null;
    adaptability.value = null;
    risk.value = null;
    parseResult.value = null;
    taskPoints.value = [];
    tasks.value = [];
    activeTaskId.value = null;
    clearance.value = null;
    lastAction.value = null;
    routeVersion.value += 1;
    closeClarify();
    picking.value = null;
    // 切换对话时把忙碌标记清掉：否则原对话的「规划中」会挂到新对话上，
    // 新对话连消息都发不出去（sendInstruction 里 chatBusy 会直接 return）
    busy.value = '';
    chatBusy.value = false;
    planProgress.value = null;
  }

  // 任何来源把 picking 清空（Esc / 点取消 / 选完点）都要让弹框退出「等选点」状态
  watch(picking, (value) => {
    if (!value) clarify.pickingKey = null;
  });

  // 切换「全部显示 / 只看当前」要重画地图，并把选择留到下次打开
  watch(showAllRoutes, () => {
    routeVersion.value += 1;
    void persist();
  });

  return {
    draft,
    plan,
    allocation,
    adaptability,
    risk,
    parseResult,
    taskPoints,
    tasks,
    activeTaskId,
    activeRoute,
    showAllRoutes,
    visibleRoutes,
    fitTasks,
    routeStats,
    riskTarget,
    applyRiskTarget,
    clearance,
    picking,
    busy,
    chatBusy,
    canCancel,
    cancelRunning,
    planProgress,
    lastAction,
    routeVersion,
    focus,
    mapNotice,
    clarify,
    canPlan,
    runPlan,
    runAllocation,
    runAdaptability,
    runRisk,
    queryClearance,
    sendInstruction,
    restore,
    clearAll,
    persist,
    selectTask,
    taskTitle,
    selectedUavLonLat,
    taskFromDraft,
    toLocalPoint,
    clarifyAddRow,
    clarifyRemoveRow,
    refreshAutoAlt,
    clarifyPick,
    clarifyApplyPoint,
    clarifyCancelPick,
    clarifyCancel,
    clarifyConfirm,
  };
});
