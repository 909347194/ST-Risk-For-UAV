<template>
  <aside class="sidebar" :class="{ collapsed: !open }">
    <div class="brand">
      <div class="logo">ST</div>
      <div class="brand-text">
        <div class="brand-name">ST-Risk UAV</div>
        <div class="brand-sub">时空风险 · 航迹规划</div>
      </div>
    </div>

    <button class="new-chat" @click="createSpace">
      <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
        <path d="M12 5v14M5 12h14" stroke-linecap="round" />
      </svg>
      新建对话
    </button>

    <div class="section-label">对话工程</div>
    <div class="space-list">
      <button
        v-for="space in session.spaces"
        :key="space.id"
        class="space-item"
        :class="{ active: space.id === session.current?.id }"
        @click="openSpace(space.id)"
      >
        <div class="space-main">
          <span class="space-title ellipsis">{{ space.title }}</span>
          <span class="space-time">{{ timeAgo(space.updatedAt) }}</span>
        </div>
        <span class="space-hash mono">#{{ space.id.slice(0, 6) }}</span>
      </button>
      <div v-if="session.spaces.length === 0" class="space-empty">还没有工程</div>
    </div>

    <template v-if="mission.tasks.length > 0">
      <div class="section-label task-label">
        任务
        <span class="label-count">{{ mission.tasks.length }}</span>
      </div>
      <div class="task-list">
        <button
          v-for="(task, index) in mission.tasks"
          :key="task.id"
          class="task-item"
          :class="{ active: task.id === mission.activeTaskId }"
          @click="pickTask(task.id)"
        >
          <div class="task-head">
            <span class="task-no">任务{{ cnNum(index) }}</span>
            <span class="task-title ellipsis">{{ task.title }}</span>
          </div>
          <div class="task-meta">
            <span class="task-kind">{{ task.kind === 'allocation' ? '投送' : '航线' }}</span>
            <span class="mono ellipsis">{{ task.assignee ?? task.uavId }}</span>
            <span v-if="task.status === 'pending'" class="task-state">规划中</span>
            <span v-else-if="task.status === 'failed'" class="task-state fail">失败</span>
            <span v-else-if="task.route || task.plan" class="task-state mono">{{ fmtDistance(taskDistance(task)) }}</span>
            <span v-if="task.route?.returnHome" class="task-state">返航</span>
          </div>
        </button>
      </div>
    </template>

    <div class="sidebar-foot">
      <div class="foot-row">
        <span class="dot" :class="fleet.nodeOnline ? 'ok' : 'danger'"></span>
        Node
        <span class="dot" :class="fleet.pythonOnline ? 'ok' : 'danger'"></span>
        Python
      </div>
      <div class="foot-model ellipsis">{{ fleet.model?.name ?? '空域模型未连接' }}</div>
    </div>
  </aside>
</template>

<script setup lang="ts">
import { useSessionStore } from '../stores/session';
import { useFleetStore } from '../stores/fleet';
import { useMissionStore } from '../stores/mission';
import { fmtDistance } from '../lib/format';

defineProps<{ open: boolean }>();
const emit = defineEmits<{ select: []; created: [] }>();

const session = useSessionStore();
const fleet = useFleetStore();
const mission = useMissionStore();

function timeAgo(iso: string): string {
  const diff = Date.now() - new Date(iso).getTime();
  if (!Number.isFinite(diff) || diff < 0) return '刚刚';
  const min = Math.floor(diff / 60000);
  if (min < 1) return '刚刚';
  if (min < 60) return `${min} 分钟前`;
  const hour = Math.floor(min / 60);
  if (hour < 24) return `${hour} 小时前`;
  return `${Math.floor(hour / 24)} 天前`;
}

async function createSpace() {
  const meta = await session.create();
  mission.clearAll();
  emit('created');
  void meta;
}

async function openSpace(id: string) {
  if (id === session.current?.id) return;
  const data = await session.open(id);
  mission.clearAll();
  mission.restore(data.state as Record<string, unknown>);
  const modelId = (data.state as { modelId?: string }).modelId;
  if (modelId && fleet.models.some((m) => m.id === modelId)) {
    await fleet.selectModel(modelId);
  }
  emit('select');
}

const CN_NUM = ['一', '二', '三', '四', '五', '六', '七', '八', '九', '十'];

/** 任务卡上显示的距离：单机巡回看整条航线，单段看 plan */
function taskDistance(task: {
  route?: { totalDistance: number } | null;
  plan?: { plan: { totalDistance: number } } | null;
}): number {
  return task.route?.totalDistance ?? task.plan?.plan.totalDistance ?? 0;
}

function cnNum(index: number): string {
  return CN_NUM[index] ?? String(index + 1);
}

/** 点任务：只显示这条任务的航线，其它航线全部清掉。
 *  注意不要发 select 事件 —— 那是「切换工程」的语义，
 *  父组件收到后会再用旧 state 恢复一次，把刚选的任务覆盖回去。 */
function pickTask(id: string) {
  void mission.selectTask(id);
}
</script>

<style scoped>
.sidebar {
  width: 236px;
  flex: 0 0 236px;
  height: 100%;
  background: #fbfcfe;
  border-right: 1px solid var(--line);
  display: flex;
  flex-direction: column;
  padding: 14px 10px 10px;
  transition: width 0.22s ease, flex-basis 0.22s ease, padding 0.22s ease;
  overflow: hidden;
}
.sidebar.collapsed {
  width: 0;
  flex-basis: 0;
  padding-left: 0;
  padding-right: 0;
  border-right: 0;
}
.brand {
  display: flex;
  align-items: center;
  gap: 9px;
  padding: 0 6px 14px;
  min-width: 200px;
}
.logo {
  width: 30px;
  height: 30px;
  border-radius: 9px;
  background: linear-gradient(135deg, #2563eb, #1e40af);
  color: #fff;
  font-size: 12px;
  font-weight: 700;
  display: grid;
  place-items: center;
  letter-spacing: -0.4px;
}
.brand-name {
  font-size: 13px;
  font-weight: 600;
}
.brand-sub {
  font-size: 10.5px;
  color: var(--muted);
  margin-top: 1px;
}
.new-chat {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  height: 34px;
  border-radius: 9px;
  border: 1px solid var(--line);
  background: #fff;
  color: var(--text);
  font-size: 12.5px;
  cursor: pointer;
  box-shadow: var(--shadow-sm);
  min-width: 200px;
}
.new-chat:hover {
  border-color: rgba(37, 99, 235, 0.35);
  color: var(--brand);
  background: var(--brand-soft);
}
.section-label {
  font-size: 10.5px;
  color: var(--muted);
  padding: 16px 8px 6px;
  min-width: 200px;
}
.space-list {
  flex: 0 1 auto;
  max-height: 32%;
  overflow-y: auto;
  min-width: 200px;
}
.task-label {
  display: flex;
  align-items: center;
  gap: 6px;
  border-top: 1px solid var(--line);
  margin-top: 8px;
  padding-top: 12px;
}
.label-count {
  font-size: 9.5px;
  line-height: 1;
  padding: 2px 5px;
  border-radius: 20px;
  background: var(--brand-soft);
  color: var(--brand);
}
.task-list {
  flex: 1 1 auto;
  min-height: 0;
  overflow-y: auto;
  min-width: 200px;
  padding-bottom: 4px;
}
.task-item {
  width: 100%;
  border: 0;
  background: transparent;
  border-radius: 9px;
  padding: 7px 8px;
  text-align: left;
  cursor: pointer;
  display: flex;
  flex-direction: column;
  gap: 3px;
}
.task-item:hover {
  background: rgba(15, 23, 42, 0.04);
}
.task-item.active {
  background: var(--brand-soft);
}
.task-head {
  display: flex;
  align-items: baseline;
  gap: 5px;
  width: 100%;
  min-width: 0;
}
.task-no {
  flex: 0 0 auto;
  font-size: 10px;
  color: var(--brand);
  background: rgba(37, 99, 235, 0.08);
  border-radius: 5px;
  padding: 1px 4px;
}
.task-item.active .task-no {
  background: rgba(37, 99, 235, 0.16);
}
.task-title {
  flex: 1;
  min-width: 0;
  font-size: 12px;
  color: var(--text);
  font-weight: 500;
}
.task-meta {
  display: flex;
  align-items: center;
  gap: 6px;
  padding-left: 2px;
  font-size: 10px;
  color: var(--muted);
  min-width: 0;
}
.task-kind {
  flex: 0 0 auto;
  color: #64748b;
}
.task-meta .mono {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.task-state {
  flex: 0 0 auto;
  margin-left: auto;
  color: #0f766e;
}
.task-state.fail {
  color: #b91c1c;
}
.space-item {
  width: 100%;
  border: 0;
  background: transparent;
  border-radius: 9px;
  padding: 8px 8px;
  text-align: left;
  cursor: pointer;
  display: flex;
  flex-direction: column;
  gap: 3px;
}
.space-item:hover {
  background: rgba(15, 23, 42, 0.04);
}
.space-item.active {
  background: var(--brand-soft);
}
.space-main {
  display: flex;
  align-items: baseline;
  gap: 6px;
  width: 100%;
}
.space-title {
  flex: 1;
  font-size: 12.5px;
  color: var(--text);
  font-weight: 500;
}
.space-time {
  font-size: 10px;
  color: var(--muted);
  flex: 0 0 auto;
}
.space-hash {
  font-size: 10px;
  color: var(--muted);
}
.space-empty {
  font-size: 11.5px;
  color: var(--muted);
  padding: 10px 8px;
}
.sidebar-foot {
  border-top: 1px solid var(--line);
  padding: 10px 8px 2px;
  min-width: 200px;
}
.foot-row {
  display: flex;
  align-items: center;
  gap: 5px;
  font-size: 10.5px;
  color: var(--muted);
}
.foot-model {
  margin-top: 4px;
  font-size: 10.5px;
  color: var(--muted);
}
</style>
