// 任务编排 store — 对话驱动 + 手动工具共用同一套执行逻辑

import { defineStore } from 'pinia';
import { computed, reactive, ref } from 'vue';
import { errorText, nodeApi } from '@/api/node';
import { pythonApi } from '@/api/python';
import type {
  AllocationResult,
  ClearanceResult,
  ParseResult,
  ParsedTask,
  PlanResult,
  PlanRouteResult,
  Uav,
} from '@/api/types';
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

export type PickTarget = 'start' | 'goal' | null;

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
}

export interface LastAction {
  title: string;
  status: 'ok' | 'fail';
  detail: string;
  ts: string;
}

const DEFAULT_START = { lon: 91.1173563, lat: 29.6579511 };
const DEFAULT_GOAL = { lon: 91.1313483, lat: 29.6516869 };

export const useMissionStore = defineStore('workspace-mission', () => {
  const draft = reactive({
    start: { ...DEFAULT_START },
    goal: { ...DEFAULT_GOAL },
    flightAltitude: 80,
    algorithm: 'astar' as 'astar' | 'rrt',
    /** 任务分配算法：对话与工具面板共用同一份选择 */
    allocationAlgorithm: 'hungarian' as 'hungarian' | 'auction' | 'de' | 'cw',
    speed: 12,
    searchMargin: 150,
    taskId: 'task-01',
  });

  const plan = ref<PlanResult | null>(null);
  const allocation = ref<AllocationResult | null>(null);
  const adaptability = ref<{ results: Array<Record<string, unknown>>; best: string | null } | null>(null);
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
  const lastAction = ref<LastAction | null>(null);
  const routeVersion = ref(0);
  const focus = ref<{ lon: number; lat: number; alt: number; ts: number } | null>(null);
  const mapNotice = ref('');

  const canPlan = computed(() => Boolean(draft.start.lon && draft.goal.lon));

  /** 当前任务如果是单机巡回，返回整条航线（去程各段 + 返航段） */
  const activeRoute = computed<MissionRoute | null>(() => {
    const task = tasks.value.find((t) => t.id === activeTaskId.value);
    return task?.route ?? null;
  });

  /** 右侧「航程 / 预计 / 航点 / 高度」统一口径：巡回看整条航线，单段看 plan */
  const routeStats = computed(() => {
    const route = activeRoute.value;
    if (route) {
      return {
        distance: route.totalDistance,
        duration: route.estimatedTime,
        waypoints: route.waypointCount,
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
      alt: p.flightAltitude ?? 0,
      stops: 1,
      returnHome: false,
    };
  });

  function setLastAction(title: string, status: 'ok' | 'fail', detail: string) {
    lastAction.value = { title, status, detail, ts: new Date().toISOString() };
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

  /** 点选任务：只保留这条航线，其它航线一律清掉 */
  async function selectTask(id: string): Promise<void> {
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

    focus.value = {
      lon: (task.start.lon + task.goal.lon) / 2,
      lat: (task.start.lat + task.goal.lat) / 2,
      alt: Math.max(1200, task.route ? task.route.totalDistance * 0.9 : task.plan ? task.plan.plan.totalDistance * 1.4 : 2200),
      ts: Date.now(),
    };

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
    try {
      const start = uavLonLat(task.assignee ?? task.uavId) ?? preferredStartLonLat() ?? task.start;
      const result = await runPlan({ start, goal: task.goal, alt: task.alt, uavId: task.assignee ?? task.uavId, silent: true });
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
      lastAllocation: allocation.value ? allocation.value.allocations : null,
      updatedAt: new Date().toISOString(),
    });
  }

  async function runPlan(overrides?: {
    start?: { lon: number; lat: number };
    goal?: { lon: number; lat: number };
    alt?: number;
    uavId?: string;
    silent?: boolean;
  }): Promise<PlanResult> {
    const fleet = useFleetStore();
    const session = useSessionStore();
    if (!fleet.model) throw new Error('空域模型未加载');

    const start = overrides?.start ?? draft.start;
    const goal = overrides?.goal ?? draft.goal;
    const alt = clampAlt(overrides?.alt ?? draft.flightAltitude);
    const uavId = overrides?.uavId ?? fleet.selectedUavId ?? 'uav-01';
    const speed = fleet.uavs.find((u) => u.id === uavId)?.speed ?? draft.speed;

    busy.value = 'plan';
    try {
      const result = await nodeApi.plan({
        modelId: fleet.modelId,
        uavId,
        taskId: draft.taskId,
        start: { ...start, alt },
        goal: { ...goal, alt },
        flightAltitude: alt,
        searchMargin: draft.searchMargin,
        algorithm: draft.algorithm,
        speed,
      });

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

      const detail = `${fmtDistance(result.plan.totalDistance)} · ${fmtDuration(result.plan.estimatedTime)} · ${result.plan.waypointCount} 航点`;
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
      const message = errorText(err);
      setLastAction('航线规划', 'fail', message);
      await session.log({ action: '航线规划', status: 'fail', detail: message });
      throw new Error(message);
    } finally {
      busy.value = '';
    }
  }

  async function runAllocation(req: {
    uavs: Uav[];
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
  }) {
    const session = useSessionStore();
    busy.value = 'allocate';
    try {
      const result = await pythonApi.allocate({
        uavs: req.uavs,
        tasks: req.tasks,
        algorithm: req.algorithm ?? draft.allocationAlgorithm,
        stations: req.stations ?? [],
        energy_strategy: req.energy_strategy ?? 'none',
      });
      allocation.value = result;
      const detail = `${result.allocations.length} 条分配 · ${result.unassigned_tasks.length} 个未分配 · ${result.algorithm_used}`;
      setLastAction('任务分配', 'ok', detail);
      await session.log({ action: '任务分配', status: 'ok', detail });
      await persist();
      return result;
    } catch (err) {
      const message = errorText(err);
      setLastAction('任务分配', 'fail', message);
      await session.log({ action: '任务分配', status: 'fail', detail: message });
      throw new Error(message);
    } finally {
      busy.value = '';
    }
  }

  async function runAdaptability(payload: {
    uavs: Uav[];
    task: { id: string; position: { x: number; y: number; z: number }; priority: string; payload_weight: number; time_limit: number | null };
    min_battery_reserve?: number;
  }) {
    const session = useSessionStore();
    busy.value = 'adapt';
    try {
      const result = await pythonApi.batchAdaptability({
        uavs: payload.uavs,
        task: payload.task,
        min_battery_reserve: payload.min_battery_reserve ?? 0.2,
      });
      adaptability.value = {
        results: result.results as unknown as Array<Record<string, unknown>>,
        best: result.best_uav_id,
      };
      const best = result.results.find((r) => r.uav_id === result.best_uav_id);
      const detail = best
        ? `最优 ${best.uav_id} · 适配分 ${(best.score * 100).toFixed(0)}%`
        : `已评估 ${result.results.length} 架`;
      setLastAction('适配评估', 'ok', detail);
      await session.log({ action: '适配评估', status: 'ok', detail });
      return result;
    } catch (err) {
      const message = errorText(err);
      setLastAction('适配评估', 'fail', message);
      await session.log({ action: '适配评估', status: 'fail', detail: message });
      throw new Error(message);
    } finally {
      busy.value = '';
    }
  }

  async function runRisk(payload: {
    uav: Uav;
    task: { id: string; position: { x: number; y: number; z: number }; priority: string; payload_weight: number; time_limit: number | null };
    weather_factor: number;
  }) {
    const session = useSessionStore();
    busy.value = 'risk';
    try {
      const result = await pythonApi.assessRisk({
        uav: payload.uav,
        task: payload.task,
        weather_factor: payload.weather_factor,
      });
      risk.value = result as unknown as Record<string, unknown>;
      const assessment = result.assessment;
      const detail = `${assessment.risk_level.toUpperCase()} · 综合 ${(assessment.overall_score * 100).toFixed(0)}% · ${result.pass_check ? '通过' : '未通过'}`;
      setLastAction('风险评估', 'ok', detail);
      await session.log({ action: '风险评估', status: 'ok', detail });
      return result;
    } catch (err) {
      const message = errorText(err);
      setLastAction('风险评估', 'fail', message);
      await session.log({ action: '风险评估', status: 'fail', detail: message });
      throw new Error(message);
    } finally {
      busy.value = '';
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

  /** 对话入口：判断意图，分别走航线规划 / 任务分配 */
  async function sendInstruction(text: string) {
    const session = useSessionStore();
    const fleet = useFleetStore();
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
    const wantsAllocation = /(分配|派|调度|几架|架次|运力)/.test(content) && !/(航线|规划|航迹)/.test(content);
    let flow: 'tour' | 'allocate' | 'plan' = wantsAllocation ? 'allocate' : 'plan';
    const flowLabel = () => (flow === 'plan' ? '航线规划' : flow === 'tour' ? '单机巡回' : '任务分配');
    try {
      // 先解析一次：两条流都要用它，单机巡回也要靠它判定
      busy.value = 'parse';
      const parsed = await nodeApi.parseInstruction(content);
      parseResult.value = parsed;
      busy.value = '';

      if (parsed.singleCraftTour) {
        flow = 'tour';
        await tourFlow(content, parsed);
      } else if (wantsAllocation) {
        await allocationFlow(content, parsed);
      } else {
        await planFlow(content, parsed);
      }
    } catch (err) {
      const message = errorText(err);
      session.pushMessage('assistant', message, 'error');
      setLastAction(flowLabel(), 'fail', message);
      void session.log({ action: flowLabel(), status: 'fail', detail: message });
    } finally {
      chatBusy.value = false;
      busy.value = '';
    }
  }

  async function planFlow(text: string, parsed: ParseResult) {
    const session = useSessionStore();
    const fleet = useFleetStore();

    const usable = parsed.tasks.filter((t) => t.poi && !t.coordinateMissing);
    if (usable.length === 0) {
      throw new Error('没有从这句话里识别到真实地名，试试「从布达拉宫飞往八廓街，80 米」。');
    }

    // 只说了目的地时，起点取有机可飞的那一架，不再回落到固定在布达拉宫的默认点
    let start = preferredStartLonLat() ?? { ...DEFAULT_START };
    let goal = { ...DEFAULT_GOAL };
    if (usable.length >= 2) {
      start = { lon: usable[0].poi!.lon, lat: usable[0].poi!.lat };
      goal = { lon: usable[usable.length - 1].poi!.lon, lat: usable[usable.length - 1].poi!.lat };
    } else {
      goal = { lon: usable[0].poi!.lon, lat: usable[0].poi!.lat };
    }

    const alt = clampAlt(altitudeFromText(text) ?? draft.flightAltitude);
    const uavId = fleet.selectedUavId ?? fleet.uavs[0]?.id ?? 'uav-01';
    const route = await runPlan({ start, goal, alt, silent: true });

    // 识别到的任务立刻进左侧「任务」栏，并成为当前显示的任务
    const task = addTask({
      title: summarize(usable, text),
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
    });
    activeTaskId.value = task.id;
    await persist();

    const warnings = parsed.warnings.length > 0 ? `\n提示：${parsed.warnings.join('；')}` : '';
    session.pushMessage(
      'assistant',
      `【${task.title}】航线已生成：${usable[0].name} → ${usable[usable.length - 1].name}，巡航 ${route.flightAltitude ?? alt} m，航程 ${fmtDistance(route.plan.totalDistance)}，预计 ${fmtDuration(route.plan.estimatedTime)}，${route.plan.waypointCount} 个航点。左侧任务栏点它可随时回看这条航线。${warnings}`,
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
  function pickTourUav(stops: Array<{ x: number; y: number }>, returnHome: boolean): Uav {
    const fleet = useFleetStore();
    const pool = fleet.uavs.filter((u) => u.status !== 'offline' && u.status !== 'maintenance');
    const candidates = pool.length > 0 ? pool : fleet.uavs;
    if (candidates.length === 0) throw new Error('机队里没有可用无人机');

    const cost = (uav: Uav) => {
      let total = 0;
      let prev = { x: uav.position.x, y: uav.position.y };
      for (const stop of stops) {
        total += Math.hypot(stop.x - prev.x, stop.y - prev.y);
        prev = { x: stop.x, y: stop.y };
      }
      if (returnHome) total += Math.hypot(prev.x - uav.position.x, prev.y - uav.position.y);
      return total / Math.max(1, uav.speed || draft.speed);
    };

    return candidates.reduce((best, uav) => (cost(uav) < cost(best) ? uav : best), candidates[0]);
  }

  /**
   * 单机多点巡回：一句话说「一架机巡航 A、B、C」时的正确语义 ——
   * 同一架机按顺序飞完所有点，末尾按需返航，全程一条航线。
   * 不能交给分配器：CW/匈牙利会把三个点拆给多架机（用户看到的「两台无人机」）。
   */
  async function tourFlow(text: string, parsed: ParseResult) {
    const session = useSessionStore();
    const fleet = useFleetStore();
    const usable = parsed.tasks.filter((t) => t.poi && !t.coordinateMissing);
    if (usable.length < 2) throw new Error('单机巡回至少需要两个真实地名，试试「派一架无人机巡航大昭寺、八廓街」。');
    if (!fleet.model) throw new Error('空域模型未加载');

    const alt = clampAlt(altitudeFromText(text) ?? draft.flightAltitude);
    const returnHome = parsed.returnHome !== false;
    const stops = usable.map((t) => ({
      name: String(t.poi!.name).split(/\s+/)[0] || t.name,
      lon: t.poi!.lon,
      lat: t.poi!.lat,
      x: t.position.x,
      y: t.position.y,
    }));

    const assignee = pickTourUav(stops, returnHome);
    const start = uavLonLat(assignee.id) ?? preferredStartLonLat() ?? { ...DEFAULT_START };

    busy.value = 'plan';
    try {
      const result = await nodeApi.planRoute({
        modelId: fleet.modelId,
        uavId: assignee.id,
        taskId: `tour-${Date.now().toString(36)}`,
        start: { ...start, alt },
        stops: stops.map((s) => ({ lon: s.lon, lat: s.lat, alt })),
        returnToStart: returnHome,
        flightAltitude: alt,
        searchMargin: draft.searchMargin,
        algorithm: draft.algorithm,
        speed: assignee.speed || draft.speed,
      });

      const route = toMissionRoute(result, stops);
      const task = addTask({
        title: summarizeTour(usable, text),
        kind: 'route',
        instruction: text,
        start: { ...start },
        goal: { lon: stops[stops.length - 1].lon, lat: stops[stops.length - 1].lat },
        alt,
        uavId: assignee.id,
        algorithm: draft.algorithm,
        plan: null,
        route,
        assignee: assignee.id,
        status: 'ready',
      });

      // 巡航航线自带停靠点标注，清掉上一轮的分配点；分配结果也清掉，免得「已分配 3 条」误导
      taskPoints.value = [];
      allocation.value = null;
      plan.value = null;
      activeTaskId.value = task.id;
      routeVersion.value += 1;
      draft.start = { ...start };
      draft.goal = { ...task.goal };
      draft.flightAltitude = alt;

      const lons = stops.map((s) => s.lon);
      const lats = stops.map((s) => s.lat);
      focus.value = {
        lon: (Math.min(...lons) + Math.max(...lons)) / 2,
        lat: (Math.min(...lats) + Math.max(...lats)) / 2,
        alt: Math.max(1400, route.totalDistance * 0.8),
        ts: Date.now(),
      };

      const chain = `${stops.map((s, i) => `${i + 1}.${s.name}`).join(' → ')}${route.returnHome ? ' → 返航' : ''}`;
      const detail = `${route.waypointCount} 航点 · ${route.legs.length} 段${route.returnHome ? '（含返航）' : ''}`;
      setLastAction('航线规划', 'ok', `${task.title} · ${fmtDistance(route.totalDistance)} · ${detail}`);
      await session.log({ action: '航线规划', status: 'ok', detail: `${task.title} ${detail}` });
      await persist();

      const warnings = parsed.warnings.length > 0 ? `\n提示：${parsed.warnings.join('；')}` : '';
      session.pushMessage(
        'assistant',
        `【${task.title}】由 1 架 ${assignee.id} 依次飞：${chain}。\n总航程 ${fmtDistance(route.totalDistance)}，预计 ${fmtDuration(route.estimatedTime)}，${route.waypointCount} 个航点，巡航 ${alt} m，算法 ${route.algorithm}。${warnings}`,
        'plan',
        {
          distance: route.totalDistance,
          duration: route.estimatedTime,
          waypoints: route.waypointCount,
          algorithm: route.algorithm,
        },
      );
    } catch (err) {
      const message = errorText(err);
      setLastAction('航线规划', 'fail', message);
      await session.log({ action: '航线规划', status: 'fail', detail: message });
      throw new Error(message);
    } finally {
      busy.value = '';
    }
  }

  async function allocationFlow(text: string, parsed: ParseResult) {
    const session = useSessionStore();
    const fleet = useFleetStore();

    const usable = parsed.tasks.filter((t) => t.poi && !t.coordinateMissing);
    if (usable.length === 0) {
      throw new Error('没识别到任务地点，试试「派三架无人机去大昭寺」。');
    }

    taskPoints.value = usable.map((t) => ({
      id: t.id,
      name: t.name,
      lon: t.poi!.lon,
      lat: t.poi!.lat,
      priority: t.priority,
    }));
    focus.value = { lon: usable[0].poi!.lon, lat: usable[0].poi!.lat, alt: 2600, ts: Date.now() };

    // 话里没点名算法时，用界面上选中的那个，而不是永远 hungarian
    const explicitAlgorithm = /(匈牙利|拍卖|蚁群|差分|hungarian|auction|\bcw\b|\bde\b)/i.test(text);
    const algorithm = explicitAlgorithm ? parsed.request.algorithm : draft.allocationAlgorithm;

    const result = await runAllocation({
      uavs: parsed.request.uavs as unknown as Uav[],
      tasks: parsed.request.tasks,
      algorithm,
      stations: parsed.request.stations,
      energy_strategy: parsed.request.energy_strategy,
    });

    // 每个识别到的任务都进左侧任务栏；点它才显示对应无人机到该点的航线
    const created: MissionTask[] = usable.map((t) => {
      const assignee = result.allocations.find((a) => a.task_id === t.id)?.uav_id ?? null;
      const start = uavLonLat(assignee) ?? preferredStartLonLat() ?? { ...draft.start };
      const alt = clampAlt(draft.flightAltitude);
      return addTask({
        title: summarize([t], text),
        kind: 'allocation',
        instruction: text,
        start: { ...start },
        goal: { lon: t.poi!.lon, lat: t.poi!.lat },
        alt,
        uavId: assignee ?? fleet.selectedUavId ?? 'uav-01',
        algorithm: draft.algorithm,
        plan: null,
        assignee,
        status: 'ready',
      });
    });

    const lines = result.allocations.map((a) => `${a.uav_id} → ${a.task_id}（代价 ${a.estimated_cost.toFixed(0)}）`);
    const unassigned = result.unassigned_tasks.length > 0 ? `\n未分配：${result.unassigned_tasks.join('、')}` : '';
    session.pushMessage(
      'assistant',
      `识别到 ${usable.length} 个任务（${usable.map((t) => `${t.name}/${PRIORITY_TEXT[t.priority] ?? t.priority}`).join('、')}），算法 ${result.algorithm_used}。\n${lines.join('\n')}${unassigned}\n已加入左侧任务栏，点任意一条即可查看该任务的航线。`,
      'allocate',
      { allocations: result.allocations.length, unassigned: result.unassigned_tasks.length, algorithm: result.algorithm_used },
    );
    void fleet.loadUavs();

    // 默认展开第一个任务，避免“分配完却没有航线”
    if (created.length > 0) await selectTask(created[0].id);
  }

  function restore(state: Record<string, unknown> | null) {
    if (!state) return;
    const savedDraft = state.draft as Partial<typeof draft> | undefined;
    if (savedDraft) {
      if (savedDraft.start) draft.start = savedDraft.start;
      if (savedDraft.goal) draft.goal = savedDraft.goal;
      if (savedDraft.flightAltitude) draft.flightAltitude = savedDraft.flightAltitude;
      if (savedDraft.algorithm) draft.algorithm = savedDraft.algorithm;
      if (savedDraft.allocationAlgorithm) draft.allocationAlgorithm = savedDraft.allocationAlgorithm;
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
  }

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
    routeStats,
    clearance,
    picking,
    busy,
    chatBusy,
    lastAction,
    routeVersion,
    focus,
    mapNotice,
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
  };
});
