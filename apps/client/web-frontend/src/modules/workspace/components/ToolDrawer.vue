<template>
  <div v-if="floating && open" class="scrim" @click="$emit('close')"></div>
  <div class="drawer" :class="{ open, floating }">
    <div class="drawer-head">
      <div class="tabs">
        <button
          v-for="tab in tabs"
          :key="tab.key"
          :class="{ active: active === tab.key }"
          @click="active = tab.key"
        >
          {{ tab.label }}
        </button>
      </div>
      <button class="icon-btn sm" title="关闭工具面板" aria-label="关闭工具面板" @click="$emit('close')">
        ×
      </button>
    </div>

    <div class="drawer-body">
      <!-- 规划 -->
      <section v-if="active === 'plan'" class="pane">
        <div class="pane-title">航线规划</div>
        <div class="pane-sub">坐标可手填，也可在地图上点选。</div>

        <div class="point-block">
          <div class="point-head">
            <span class="dot start"></span>起点
            <button class="mini-btn" @click="mission.picking = 'start'">地图选点</button>
          </div>
          <div class="grid-2">
            <input v-model.number="mission.draft.start.lon" class="input mono" type="number" step="0.00001" />
            <input v-model.number="mission.draft.start.lat" class="input mono" type="number" step="0.00001" />
          </div>
        </div>

        <div class="point-block">
          <div class="point-head">
            <span class="dot goal"></span>终点
            <button class="mini-btn" @click="mission.picking = 'goal'">地图选点</button>
          </div>
          <div class="grid-2">
            <input v-model.number="mission.draft.goal.lon" class="input mono" type="number" step="0.00001" />
            <input v-model.number="mission.draft.goal.lat" class="input mono" type="number" step="0.00001" />
          </div>
        </div>

        <div class="grid-2">
          <div class="field">
            <label>巡航高度 (m)</label>
            <input
              v-model.number="mission.draft.flightAltitude"
              class="input"
              type="number"
              step="5"
              min="10"
              max="120"
              title="pp1 真高带 10–120 m，越界会被拒"
            />
            <span class="hint">真高带 10–120 m</span>
          </div>
          <div class="field">
            <label>搜索余量 (m)</label>
            <input v-model.number="mission.draft.searchMargin" class="input" type="number" step="10" />
          </div>
        </div>
        <div class="grid-2">
          <div class="field">
            <label>算法</label>
            <select v-model="mission.draft.algorithm" class="select">
              <option value="astar">A*（栅格）</option>
              <option value="rrt">RRT</option>
            </select>
          </div>
          <div class="field">
            <label>无人机</label>
            <select v-model="fleet.selectedUavId" class="select">
              <option v-for="uav in fleet.uavs" :key="uav.id" :value="uav.id">{{ uav.id }}</option>
            </select>
          </div>
        </div>

        <button class="btn primary wide" :disabled="mission.busy === 'plan'" @click="runPlan">
          {{ mission.busy === 'plan' ? '规划中…' : '开始规划' }}
        </button>

        <div v-if="localError" class="error">{{ localError }}</div>
        <div v-if="mission.plan" class="result">
          <div class="result-row"><span>航程</span><b>{{ fmtDistance(mission.plan.plan.totalDistance) }}</b></div>
          <div class="result-row"><span>预计</span><b>{{ fmtDuration(mission.plan.plan.estimatedTime) }}</b></div>
          <div class="result-row"><span>航点</span><b>{{ mission.plan.plan.waypointCount }}</b></div>
          <div class="result-row"><span>算法</span><b>{{ mission.plan.algorithm }}</b></div>
        </div>
      </section>

      <!-- 分配 -->
      <section v-else-if="active === 'allocate'" class="pane">
        <div class="pane-title">任务分配</div>
        <div class="pane-sub">任务点按当前空域模型换算成局部米制，交给 Python 分配器。</div>

        <div class="task-list">
          <div v-for="(task, index) in tasks" :key="task.key" class="task-item">
            <div class="task-row">
              <input v-model="task.name" class="input" placeholder="任务名" />
              <button class="mini-btn danger" @click="tasks.splice(index, 1)">删除</button>
            </div>
            <div class="grid-2">
              <input v-model.number="task.lon" class="input mono" type="number" step="0.00001" />
              <input v-model.number="task.lat" class="input mono" type="number" step="0.00001" />
            </div>
            <div class="grid-2">
              <input v-model.number="task.payload" class="input" type="number" step="0.5" placeholder="载荷 kg" />
              <select v-model="task.priority" class="select">
                <option value="low">低优先级</option>
                <option value="medium">中优先级</option>
                <option value="high">高优先级</option>
                <option value="urgent">紧急</option>
              </select>
            </div>
          </div>
        </div>

        <div class="row between">
          <button class="mini-btn" @click="addTask">+ 添加任务点</button>
          <select v-model="allocAlgorithm" class="select algo-select">
            <option value="hungarian">hungarian</option>
            <option value="auction">auction</option>
            <option value="de">de</option>
            <option value="cw">cw</option>
          </select>
        </div>

        <button class="btn primary wide" :disabled="mission.busy === 'allocate'" @click="runAllocate">
          {{ mission.busy === 'allocate' ? '分配中…' : '执行分配' }}
        </button>

        <div v-if="localError" class="error">{{ localError }}</div>
        <div v-if="mission.allocation" class="result-list">
          <div v-for="item in mission.allocation.allocations" :key="item.uav_id + item.task_id" class="result-row">
            <span class="mono">{{ item.uav_id }}</span>
            <span class="arrow">→</span>
            <b>{{ taskName(item.task_id) }}</b>
            <span class="cost mono">{{ item.estimated_cost.toFixed(0) }}</span>
          </div>
          <div v-if="mission.allocation.unassigned_tasks.length" class="unassigned">
            未分配：{{ mission.allocation.unassigned_tasks.join('、') }}
          </div>
        </div>
      </section>

      <!-- 适配 -->
      <section v-else-if="active === 'adapt'" class="pane">
        <div class="pane-title">任务适配评估</div>
        <div class="pane-sub">对全机队批量评估当前终点任务的适配度。</div>

        <div class="field">
          <label>任务位置</label>
          <div class="grid-2">
            <input v-model.number="mission.draft.goal.lon" class="input mono" type="number" step="0.00001" />
            <input v-model.number="mission.draft.goal.lat" class="input mono" type="number" step="0.00001" />
          </div>
        </div>
        <div class="grid-2">
          <div class="field">
            <label>载荷 (kg)</label>
            <input v-model.number="payloadWeight" class="input" type="number" step="0.5" />
          </div>
          <div class="field">
            <label>电量保留</label>
            <input v-model.number="reserve" class="input" type="number" step="0.05" min="0" max="1" />
          </div>
        </div>

        <button class="btn primary wide" :disabled="mission.busy === 'adapt'" @click="runAdapt">
          {{ mission.busy === 'adapt' ? '评估中…' : '批量评估' }}
        </button>

        <div v-if="localError" class="error">{{ localError }}</div>
        <div v-if="mission.adaptability" class="result-list">
          <div
            v-for="row in mission.adaptability.results"
            :key="String(row.uav_id)"
            class="result-row"
            :class="{ best: row.uav_id === mission.adaptability.best }"
          >
            <span class="mono">{{ row.uav_id }}</span>
            <span class="tag" :class="row.capable ? 'ok' : 'danger'">{{ row.capable ? '可执行' : '不满足' }}</span>
            <span class="score mono">{{ Math.round(Number(row.score) * 100) }}%</span>
          </div>
          <div v-if="adaptReasons.length" class="reasons">{{ adaptReasons.join('；') }}</div>
        </div>
      </section>

      <!-- 风险 -->
      <section v-else-if="active === 'risk'" class="pane">
        <div class="pane-title">飞行风险评估</div>
        <div class="pane-sub">选定一机一任务，给出碰撞 / 气象 / 电量三项风险。</div>

        <div class="field">
          <label>无人机</label>
          <select v-model="fleet.selectedUavId" class="select">
            <option v-for="uav in fleet.uavs" :key="uav.id" :value="uav.id">{{ uav.id }}</option>
          </select>
        </div>
        <div class="field">
          <label>任务位置</label>
          <div class="grid-2">
            <input v-model.number="mission.draft.goal.lon" class="input mono" type="number" step="0.00001" />
            <input v-model.number="mission.draft.goal.lat" class="input mono" type="number" step="0.00001" />
          </div>
        </div>
        <div class="grid-2">
          <div class="field">
            <label>载荷 (kg)</label>
            <input v-model.number="payloadWeight" class="input" type="number" step="0.5" />
          </div>
          <div class="field">
            <label>气象因子 {{ weather.toFixed(1) }}</label>
            <input v-model.number="weather" type="range" min="0" max="1" step="0.1" class="range" />
          </div>
        </div>

        <button class="btn primary wide" :disabled="mission.busy === 'risk'" @click="runRisk">
          {{ mission.busy === 'risk' ? '评估中…' : '评估风险' }}
        </button>

        <div v-if="localError" class="error">{{ localError }}</div>
        <div v-if="riskView" class="result">
          <div class="risk-head">
            <span class="tag" :class="riskView.pass ? 'ok' : 'danger'">{{ riskView.pass ? '通过' : '未通过' }}</span>
            <span class="tag" :class="riskView.level === 'low' ? 'ok' : riskView.level === 'high' || riskView.level === 'critical' ? 'danger' : 'warn'">
              {{ RISK_TEXT[riskView.level] ?? riskView.level }}
            </span>
            <b class="score">{{ Math.round(riskView.overall * 100) }}%</b>
          </div>
          <div v-for="bar in riskView.bars" :key="bar.label" class="bar-row">
            <span>{{ bar.label }}</span>
            <i><em :style="{ width: bar.value * 100 + '%', background: bar.color }"></em></i>
            <span class="mono">{{ Math.round(bar.value * 100) }}%</span>
          </div>
          <div v-if="riskView.details.length" class="reasons">{{ riskView.details.join('；') }}</div>
        </div>
      </section>

      <!-- 监控 -->
      <section v-else class="pane">
        <div class="pane-title">飞行监控</div>
        <div class="pane-sub">活动机数、轨迹与告警。</div>

        <div class="monitor-head">
          <div class="mini stack">
            <span class="mini-label">活动无人机</span>
            <span class="mini-value">{{ monitor.active ?? '—' }}</span>
          </div>
          <div class="mini stack">
            <span class="mini-label">机队总数</span>
            <span class="mini-value">{{ fleet.uavs.length }}</span>
          </div>
        </div>

        <div class="field">
          <label>无人机</label>
          <select v-model="fleet.selectedUavId" class="select">
            <option v-for="uav in fleet.uavs" :key="uav.id" :value="uav.id">{{ uav.id }}</option>
          </select>
        </div>
        <div class="row">
          <button class="btn" :disabled="monitor.loading" @click="loadTrack">查轨迹</button>
          <button class="btn" :disabled="monitor.loading" @click="loadAlerts">查告警</button>
          <button class="btn" :disabled="monitor.loading" @click="loadOverview">总览</button>
        </div>

        <div v-if="localError" class="error">{{ localError }}</div>
        <div v-if="monitor.track" class="result">
          <div class="result-row"><span>轨迹点</span><b>{{ monitor.track.total }}</b></div>
          <div v-if="monitor.track.last" class="result-row">
            <span>最近位置</span>
            <b class="mono">{{ monitor.track.last.x.toFixed(0) }}, {{ monitor.track.last.y.toFixed(0) }}</b>
          </div>
          <div v-if="monitor.track.last" class="result-row">
            <span>剩余电量</span><b>{{ monitor.track.last.battery_remaining.toFixed(0) }} Wh</b>
          </div>
        </div>
        <div v-if="monitor.alerts" class="result">
          <div class="result-row"><span>告警</span><b>{{ monitor.alerts.length }}</b></div>
          <div v-for="(alert, i) in monitor.alerts" :key="i" class="alert-line">{{ alert }}</div>
          <div v-if="monitor.alerts.length === 0" class="reasons">暂无告警</div>
        </div>
      </section>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue';
import { errorText } from '@/api/node';
import { pythonApi } from '@/api/python';
import { useFleetStore } from '../stores/fleet';
import { useMissionStore } from '../stores/mission';
import { useSessionStore } from '../stores/session';
import { fmtDistance, fmtDuration, RISK_TEXT } from '../lib/format';

const props = defineProps<{ open: boolean; floating: boolean }>();
defineEmits<{ close: [] }>();

const fleet = useFleetStore();
const mission = useMissionStore();
const session = useSessionStore();

const tabs = [
  { key: 'plan', label: '规划' },
  { key: 'allocate', label: '分配' },
  { key: 'adapt', label: '适配' },
  { key: 'risk', label: '风险' },
  { key: 'monitor', label: '监控' },
] as const;

const active = ref<(typeof tabs)[number]['key']>('plan');
const localError = ref('');
// 和对话链路共用同一个算法选择，避免「工具里选了 cw，对话还是 hungarian」
const allocAlgorithm = computed({
  get: () => mission.draft.allocationAlgorithm,
  set: (value: string) => {
    mission.draft.allocationAlgorithm = value as typeof mission.draft.allocationAlgorithm;
    void mission.persist();
  },
});
const payloadWeight = ref(2);
const reserve = ref(0.2);
const weather = ref(0);

interface UiTask {
  key: string;
  name: string;
  lon: number;
  lat: number;
  payload: number;
  priority: string;
}

let taskSeq = 0;
const tasks = reactive<UiTask[]>([]);
const taskNames = reactive<Record<string, string>>({});

function addTask() {
  taskSeq += 1;
  tasks.push({
    key: `ui-${taskSeq}`,
    name: `任务 ${taskSeq}`,
    lon: mission.draft.goal.lon,
    lat: mission.draft.goal.lat,
    payload: 2,
    priority: 'medium',
  });
}

watch(
  () => props.open,
  (open) => {
    if (open && tasks.length === 0) addTask();
  },
  { immediate: true },
);

function taskName(id: string): string {
  return taskNames[id] ?? id;
}

async function runPlan() {
  localError.value = '';
  try {
    // 手动规划不属于任何已识别任务，清掉任务栏高亮，避免地图和左侧对不上
    mission.activeTaskId = null;
    await mission.runPlan();
    await mission.persist();
  } catch (err) {
    localError.value = errorText(err);
  }
}

async function runAllocate() {
  localError.value = '';
  if (tasks.length === 0) {
    localError.value = '至少添加一个任务点';
    return;
  }
  try {
    const payloadTasks = tasks.map((task) => {
      const id = `task-${Date.now().toString(36)}-${Math.random().toString(16).slice(2, 5)}`;
      taskNames[id] = task.name;
      return {
        id,
        position: mission.toLocalPoint(task.lon, task.lat),
        priority: task.priority,
        payload_weight: task.payload,
        time_limit: null,
      };
    });
    mission.taskPoints = tasks.map((task, i) => ({
      id: `ui-${i}`,
      name: task.name,
      lon: task.lon,
      lat: task.lat,
      priority: task.priority,
    }));
    await mission.runAllocation({
      uavs: fleet.uavs,
      tasks: payloadTasks,
      algorithm: allocAlgorithm.value,
      energy_strategy: 'none',
    });
    await session.log({
      action: '任务分配',
      status: 'ok',
      detail: `${payloadTasks.length} 任务 / ${allocAlgorithm.value}`,
    });
  } catch (err) {
    localError.value = errorText(err);
  }
}

async function runAdapt() {
  localError.value = '';
  try {
    const task = mission.taskFromDraft(payloadWeight.value);
    await mission.runAdaptability({
      uavs: fleet.uavs,
      task,
      min_battery_reserve: reserve.value,
    });
  } catch (err) {
    localError.value = errorText(err);
  }
}

async function runRisk() {
  localError.value = '';
  const uav = fleet.selectedUav;
  if (!uav) {
    localError.value = '先选择一架无人机';
    return;
  }
  try {
    const task = mission.taskFromDraft(payloadWeight.value);
    await mission.runRisk({ uav, task, weather_factor: weather.value });
  } catch (err) {
    localError.value = errorText(err);
  }
}

const adaptReasons = computed(() => {
  const rows = mission.adaptability?.results ?? [];
  return rows
    .filter((row) => !row.capable)
    .flatMap((row) => (Array.isArray(row.reasons) ? row.reasons : []))
    .slice(0, 4) as string[];
});

const riskView = computed(() => {
  const data = mission.risk as
    | {
        assessment?: {
          risk_level: string;
          overall_score: number;
          collision_risk: number;
          weather_risk: number;
          battery_risk: number;
          details: string[];
        };
        pass_check?: boolean;
      }
    | null;
  const a = data?.assessment;
  if (!a) return null;
  return {
    level: a.risk_level,
    overall: a.overall_score,
    pass: Boolean(data?.pass_check),
    details: a.details ?? [],
    bars: [
      { label: '碰撞', value: a.collision_risk, color: '#ef4444' },
      { label: '气象', value: a.weather_risk, color: '#f59e0b' },
      { label: '电量', value: a.battery_risk, color: '#2563eb' },
    ],
  };
});

const monitor = reactive<{
  active: number | null;
  loading: boolean;
  track: { total: number; last: { x: number; y: number; battery_remaining: number } | null } | null;
  alerts: string[] | null;
}>({ active: null, loading: false, track: null, alerts: null });

async function loadOverview() {
  monitor.loading = true;
  localError.value = '';
  try {
    const data = await pythonApi.monitoringOverview();
    monitor.active = data.active_uavs;
  } catch (err) {
    localError.value = errorText(err);
  } finally {
    monitor.loading = false;
  }
}

async function loadTrack() {
  if (!fleet.selectedUavId) return;
  monitor.loading = true;
  localError.value = '';
  try {
    const data = (await pythonApi.track(fleet.selectedUavId)) as {
      total: number;
      snapshots: Array<{ position: { x: number; y: number }; battery_remaining: number }>;
    };
    const last = data.snapshots[data.snapshots.length - 1];
    monitor.track = {
      total: data.total,
      last: last
        ? { x: last.position.x, y: last.position.y, battery_remaining: last.battery_remaining }
        : null,
    };
  } catch (err) {
    localError.value = errorText(err);
  } finally {
    monitor.loading = false;
  }
}

async function loadAlerts() {
  if (!fleet.selectedUavId) return;
  monitor.loading = true;
  localError.value = '';
  try {
    const data = await pythonApi.alerts(fleet.selectedUavId);
    monitor.alerts = data.alerts ?? [];
  } catch (err) {
    localError.value = errorText(err);
  } finally {
    monitor.loading = false;
  }
}

watch(
  () => props.open,
  (open) => {
    if (open) void loadOverview();
  },
);
</script>

<style scoped>
/* 推挤式：抽屉是地图旁边的兄弟节点，宽度 0 → drawer-w，地图自己让位。
   窄屏（floating）才退回覆盖式，并带一层 scrim。 */
.drawer {
  flex: 0 0 0;
  width: 0;
  min-width: 0;
  height: 100%;
  background: var(--panel);
  border-left: 0 solid var(--line);
  overflow: hidden;
  display: flex;
  flex-direction: column;
  transition:
    flex-basis 0.22s var(--ease),
    width 0.22s var(--ease);
}
.drawer.open {
  flex-basis: var(--drawer-w);
  width: var(--drawer-w);
  border-left-width: 1px;
}
.drawer.floating {
  position: fixed;
  top: var(--topbar-h);
  right: 0;
  bottom: 0;
  z-index: 35;
  box-shadow: var(--shadow-lg);
  transform: translateX(100%);
  transition: transform 0.22s var(--ease);
}
.drawer.floating.open {
  transform: translateX(0);
}
.scrim {
  position: fixed;
  inset: var(--topbar-h) 0 0 0;
  z-index: 34;
  background: rgba(15, 23, 42, 0.18);
}

.drawer-head {
  height: 44px;
  flex: 0 0 44px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 0 10px 0 12px;
  border-bottom: 1px solid var(--line);
}
.tabs {
  display: flex;
  gap: 2px;
}
.tabs button {
  border: 0;
  background: transparent;
  font-size: var(--fs-sm);
  color: var(--text-2);
  padding: 5px 10px;
  border-radius: var(--r-md);
  cursor: pointer;
  transition:
    background var(--dur) var(--ease),
    color var(--dur) var(--ease);
}
.tabs button:hover {
  background: var(--panel-sunken);
}
.tabs button.active {
  background: var(--brand-soft);
  color: var(--brand);
  font-weight: 600;
}
.drawer-body {
  flex: 1;
  overflow-y: auto;
  padding: 14px;
}
.pane {
  display: flex;
  flex-direction: column;
  gap: 10px;
  min-width: calc(var(--drawer-w) - 28px);
}
.pane-title {
  font-size: var(--fs-md);
  font-weight: 600;
}
.pane-sub {
  font-size: var(--fs-xs);
  color: var(--muted);
  margin-top: -6px;
  line-height: 1.5;
}
.point-block {
  border: 1px solid var(--line);
  border-radius: var(--r-lg);
  padding: var(--sp-2);
  display: flex;
  flex-direction: column;
  gap: 6px;
  background: var(--panel-soft);
}
.point-head {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: var(--fs-xs);
  color: var(--text-2);
}
.point-head .dot {
  width: 7px;
  height: 7px;
}
.dot.start {
  background: var(--ok);
}
.dot.goal {
  background: var(--danger);
}
.mini-btn {
  margin-left: auto;
  border: 1px solid var(--line);
  background: var(--panel);
  border-radius: var(--r-sm);
  font-size: var(--fs-xs);
  padding: 3px 8px;
  color: var(--text-2);
  cursor: pointer;
  transition:
    border-color var(--dur) var(--ease),
    background var(--dur) var(--ease);
}
.mini-btn:hover {
  border-color: var(--line-strong);
  background: var(--panel-soft);
}
.mini-btn.danger {
  color: var(--danger-text);
}
.wide {
  width: 100%;
  height: 34px;
  margin-top: 2px;
}
.result {
  border: 1px solid var(--line);
  border-radius: var(--r-lg);
  padding: 10px;
  display: flex;
  flex-direction: column;
  gap: 6px;
  background: var(--panel-soft);
}
.result-row {
  display: flex;
  align-items: center;
  gap: var(--sp-2);
  font-size: var(--fs-sm);
}
.result-row span:first-child {
  color: var(--muted);
  min-width: 60px;
}
.result-row b {
  font-weight: 600;
}
.result-list {
  border: 1px solid var(--line);
  border-radius: var(--r-lg);
  padding: 6px;
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.result-list .result-row {
  padding: 6px;
  border-radius: var(--r-sm);
}
.result-list .result-row.best {
  background: var(--ok-soft);
}
.result-list .result-row .score {
  margin-left: auto;
}
.result-list .result-row .tag {
  margin-left: 4px;
}
.arrow {
  color: var(--muted);
}
.cost {
  margin-left: auto;
  color: var(--muted);
  font-size: var(--fs-xs);
}
.task-list {
  display: flex;
  flex-direction: column;
  gap: var(--sp-2);
}
.task-item {
  border: 1px solid var(--line);
  border-radius: var(--r-lg);
  padding: var(--sp-2);
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.task-row {
  display: flex;
  gap: 6px;
  align-items: center;
}
.task-row .input {
  flex: 1;
}
.algo-select {
  width: 132px;
}
.unassigned {
  font-size: var(--fs-xs);
  color: var(--danger-text);
  padding: 4px 6px;
}
.reasons {
  font-size: var(--fs-xs);
  color: var(--muted);
  line-height: 1.5;
}
.monitor-head {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: var(--sp-2);
}
.alert-line {
  font-size: var(--fs-xs);
  color: var(--warn-text);
  background: var(--warn-soft);
  border: 1px solid var(--warn-line);
  border-radius: var(--r-sm);
  padding: 6px 8px;
}
.range {
  width: 100%;
  accent-color: var(--brand);
}
.risk-head {
  display: flex;
  align-items: center;
  gap: var(--sp-2);
}
.risk-head .score {
  margin-left: auto;
  font-size: 18px;
}
.bar-row {
  display: flex;
  align-items: center;
  gap: 7px;
  font-size: var(--fs-xs);
  color: var(--text-2);
}
.bar-row i {
  flex: 1;
  height: 6px;
  background: var(--panel-sunken);
  border-radius: 3px;
  overflow: hidden;
}
.bar-row em {
  display: block;
  height: 100%;
  border-radius: 3px;
}
</style>
