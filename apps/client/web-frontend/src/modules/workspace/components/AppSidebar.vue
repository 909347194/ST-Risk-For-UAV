<template>
  <aside class="sidebar" :class="{ collapsed: !open }">
    <div class="brand">
      <div class="logo">ST</div>
      <div class="brand-text">
        <div class="brand-name">ST-Risk UAV</div>
        <div class="brand-sub">时空风险 · 航迹规划</div>
      </div>
      <button
        class="icon-btn sm collapse-btn"
        :title="open ? '收起侧栏' : '展开侧栏'"
        :aria-label="open ? '收起侧栏' : '展开侧栏'"
        @click="$emit('toggle')"
      >
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
          <path :d="open ? 'M15 6l-6 6 6 6' : 'M9 6l6 6-6 6'" stroke-linecap="round" stroke-linejoin="round" />
        </svg>
      </button>
    </div>

    <button class="new-chat" :title="open ? '' : '新建对话'" @click="createSpace">
      <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
        <path d="M12 5v14M5 12h14" stroke-linecap="round" />
      </svg>
      <span class="label">新建对话</span>
    </button>

    <div class="section-label">
      <span class="label">对话工程</span>
      <span class="label-count">{{ session.spaces.length }}</span>
    </div>
    <!-- 标题是首句截断的，不搜根本找不到想要的那个工程 -->
    <input
      v-model="query"
      class="input search"
      type="search"
      placeholder="搜索工程标题"
      @keydown.esc.prevent="query = ''"
    />
    <div class="space-list scroll-y">
      <div
        v-for="space in filteredSpaces"
        :key="space.id"
        class="space-item"
        :class="{ active: space.id === session.current?.id }"
        :title="`${space.title} · ${timeAgo(space.updatedAt)}`"
        @click="openSpace(space.id)"
      >
        <span class="avatar" :style="{ background: avatarColor(space.id) }">{{ avatarChar(space.title) }}</span>
        <div class="space-main">
          <input
            v-if="renamingId === space.id"
            v-model="renameText"
            class="input rename"
            @click.stop
            @keydown.enter.prevent="commitRename(space.id)"
            @keydown.esc.prevent="cancelRename"
            @blur="commitRename(space.id)"
          />
          <template v-else>
            <span class="space-title ellipsis" @dblclick.stop="startRename(space)">{{ space.title }}</span>
            <span class="space-time">{{ timeAgo(space.updatedAt) }}</span>
          </template>
        </div>
        <span class="space-actions" @click.stop>
          <template v-if="pendingDeleteId === space.id">
            <button class="mini danger" @click="removeSpace(space.id)">确认删除</button>
            <button class="mini" @click="pendingDeleteId = null">取消</button>
          </template>
          <template v-else>
            <button class="mini" title="重命名" @click="startRename(space)">改名</button>
            <button class="mini" title="删除这个工程（连同对话与航线）" @click="pendingDeleteId = space.id">
              删除
            </button>
          </template>
        </span>
      </div>
      <div v-if="session.spaces.length === 0" class="space-empty label">还没有工程</div>
      <div v-else-if="filteredSpaces.length === 0" class="space-empty label">没有匹配的工程</div>
    </div>

    <template v-if="mission.tasks.length > 0">
      <div class="section-label task-label">
        <span class="label">任务</span>
        <span class="label-count">{{ mission.tasks.length }}</span>
        <button
          class="route-toggle"
          :title="mission.showAllRoutes ? '地图上同时显示全部航线，点此只看当前这条' : '地图上只看当前这条，点此显示全部航线'"
          @click="mission.showAllRoutes = !mission.showAllRoutes"
        >
          {{ mission.showAllRoutes ? '全部航线' : '仅当前' }}
        </button>
      </div>
      <div class="task-list scroll-y">
        <button
          v-for="(task, index) in mission.tasks"
          :key="task.id"
          class="task-item"
          :class="{ active: task.id === mission.activeTaskId }"
          :title="`${task.title} · ${taskStatusText(task)}`"
          @click="pickTask(task.id)"
        >
          <span class="task-no">{{ index + 1 }}</span>
          <span
            v-if="swatchColor(task.id)"
            class="task-swatch"
            :style="{ background: swatchColor(task.id) }"
            title="地图上这条航线的颜色"
          ></span>
          <div class="task-body">
            <div class="task-head">
              <span class="task-title ellipsis">{{ task.title }}</span>
            </div>
            <div class="task-meta">
              <span class="task-kind">{{ task.kind === 'allocation' ? '投送' : '航线' }}</span>
              <span class="mono ellipsis">{{ task.assignee ?? task.uavId }}</span>
              <span class="task-state" :class="taskStateClass(task)">{{ taskStatusText(task) }}</span>
            </div>
          </div>
        </button>
      </div>
    </template>
  </aside>
</template>

<script setup lang="ts">
import { computed, ref } from 'vue';
import { useSessionStore } from '../stores/session';
import { useFleetStore } from '../stores/fleet';
import { useMissionStore, type MissionTask } from '../stores/mission';
import { fmtDistance } from '../lib/format';
import type { SpaceMeta } from '@/api/types';

defineProps<{ open: boolean }>();
const emit = defineEmits<{ select: []; created: []; toggle: [] }>();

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

/**
 * 折叠态头像：标题都是「派三架无人机去大昭寺…」这类开头，首字几乎没区分度。
 * 把开头的动词 / 架数 / 「无人机去」这类填充词跳掉，取到地名那一个字，
 * 再配一个按 id 散列的底色——「大 / 八 / 罗 / 布 / 仙」比「派 / 从 / 帮」好认得多。
 */
const LEADING_NOISE =
  /^(?:[派从帮去让给把用为在再对和与及送飞往到]|[一二三四五六七八九十两\d]+\s*架?|[无人]机?|巡航|巡检|分别|依次|物资|公斤|的|、|，|,|\s)+/;
function avatarChar(title: string): string {
  const clean = (title || '').trim();
  const rest = clean.replace(LEADING_NOISE, '').trim();
  return (rest || clean || '工').slice(0, 1);
}

function avatarColor(id: string): string {
  let hash = 0;
  for (const ch of id) hash = (hash * 31 + ch.charCodeAt(0)) >>> 0;
  return `var(--series-${(hash % 8) + 1})`;
}

const query = ref('');
const filteredSpaces = computed(() => {
  const q = query.value.trim().toLowerCase();
  if (!q) return session.spaces;
  return session.spaces.filter((s) => s.title.toLowerCase().includes(q));
});

const renamingId = ref<string | null>(null);
const renameText = ref('');
const pendingDeleteId = ref<string | null>(null);

function startRename(space: SpaceMeta) {
  pendingDeleteId.value = null;
  renamingId.value = space.id;
  renameText.value = space.title;
}

function cancelRename() {
  renamingId.value = null;
  renameText.value = '';
}

async function commitRename(id: string) {
  if (renamingId.value !== id) return;
  const next = renameText.value;
  cancelRename();
  if (next.trim()) await session.rename(id, next);
}

async function removeSpace(id: string) {
  pendingDeleteId.value = null;
  if (renamingId.value === id) cancelRename();
  const switched = await session.remove(id);
  // 删的正好是当前工程：界面状态跟着切到新的当前工程
  if (switched) {
    await applyCurrent();
    emit('select');
  }
}

/** 任务卡上显示的距离：单机巡回看整条航线，单段看 plan */
function taskDistance(task: MissionTask): number {
  return task.route?.totalDistance ?? task.plan?.plan.totalDistance ?? 0;
}

function taskStatusText(task: MissionTask): string {
  if (task.status === 'pending') return '规划中';
  if (task.status === 'failed') return '失败';
  if (task.route || task.plan) return fmtDistance(taskDistance(task));
  return '待执行';
}

function taskStateClass(task: MissionTask): string {
  if (task.status === 'pending') return 'pending';
  if (task.status === 'failed') return 'fail';
  return 'done';
}

async function createSpace() {
  const meta = await session.create();
  mission.clearAll();
  emit('created');
  void meta;
}

async function openSpace(id: string) {
  if (id === session.current?.id) return;
  await session.open(id);
  await applyCurrent();
  emit('select');
}

/** 把界面状态对齐到「当前工程」：任务 / 航线 / 机型都跟着换 */
async function applyCurrent() {
  mission.clearAll();
  mission.restore(session.loadedState as Record<string, unknown>);
  const modelId = (session.loadedState as { modelId?: string }).modelId;
  if (modelId && fleet.models.some((m) => m.id === modelId)) {
    await fleet.selectModel(modelId);
  }
}

/** 点任务：高亮这条任务的航线；默认其余航线仍可见（可在「全部航线 / 仅当前」切换）。
 *  注意不要发 select 事件 —— 那是「切换工程」的语义，
 *  父组件收到后会再用旧 state 恢复一次，把刚选的任务覆盖回去。 */
function pickTask(id: string) {
  void mission.selectTask(id);
}

/** 任务卡色块：与地图上那条航线同一个 --series-N，颜色才对得上 */
function swatchColor(id: string): string {
  const item = mission.visibleRoutes.find((route) => route.id === id);
  if (!item || mission.visibleRoutes.length < 2) return '';
  return `var(--series-${(item.colorIndex % 8) + 1})`;
}
</script>

<style scoped>
.sidebar {
  width: var(--sidebar-w);
  flex: 0 0 var(--sidebar-w);
  height: 100%;
  background: var(--panel);
  border-right: 1px solid var(--line);
  display: flex;
  flex-direction: column;
  padding: var(--sp-3) 10px 10px;
  transition:
    width var(--dur) var(--ease),
    flex-basis var(--dur) var(--ease),
    padding var(--dur) var(--ease);
  overflow: hidden;
}
.sidebar.collapsed {
  width: var(--sidebar-w-collapsed);
  flex-basis: var(--sidebar-w-collapsed);
  padding-left: 8px;
  padding-right: 8px;
}

/* 折叠态：只留图标与首字头像，文字整体让位 */
.sidebar.collapsed .label,
.sidebar.collapsed .brand-text,
.sidebar.collapsed .space-main,
.sidebar.collapsed .task-body {
  display: none;
}
.sidebar.collapsed .brand {
  justify-content: center;
  padding: 0 0 var(--sp-3);
  min-width: 0;
}
.sidebar.collapsed .collapse-btn {
  display: none;
}
.sidebar.collapsed .new-chat {
  min-width: 0;
  padding: 0;
}
.sidebar.collapsed .section-label {
  justify-content: center;
  min-width: 0;
  padding: var(--sp-3) 0 6px;
}
.sidebar.collapsed .space-item,
.sidebar.collapsed .task-item {
  justify-content: center;
  padding: 6px 0;
}
.sidebar.collapsed .foot-row {
  justify-content: center;
  flex-wrap: wrap;
  gap: 4px;
}

.brand {
  display: flex;
  align-items: center;
  gap: 9px;
  padding: 0 4px var(--sp-3);
  min-width: 200px;
}
.logo {
  width: 30px;
  height: 30px;
  flex: 0 0 auto;
  border-radius: 9px;
  background: var(--brand);
  color: var(--on-brand);
  font-size: var(--fs-sm);
  font-weight: 600;
  display: grid;
  place-items: center;
  letter-spacing: -0.4px;
}
.brand-text {
  flex: 1;
  min-width: 0;
}
.brand-name {
  font-size: var(--fs-base);
  font-weight: 600;
}
.brand-sub {
  font-size: var(--fs-xs);
  color: var(--muted);
  margin-top: 1px;
}
.collapse-btn {
  color: var(--muted);
}

.new-chat {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  height: 34px;
  border-radius: var(--r-lg);
  border: 1px solid var(--line);
  background: var(--panel);
  color: var(--text);
  font-size: var(--fs-base);
  cursor: pointer;
  box-shadow: var(--shadow-sm);
  min-width: 200px;
  transition:
    background var(--dur) var(--ease),
    border-color var(--dur) var(--ease),
    color var(--dur) var(--ease);
}
.new-chat:hover {
  border-color: var(--brand-line);
  color: var(--brand);
  background: var(--brand-soft);
}

.section-label {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: var(--fs-xs);
  color: var(--muted);
  padding: var(--sp-4) 8px 6px;
  min-width: 200px;
}
.label-count {
  font-size: var(--fs-xs);
  line-height: 1;
  padding: 2px 6px;
  border-radius: var(--r-full);
  background: var(--panel-sunken);
  color: var(--text-2);
}

.space-list {
  flex: 0 1 auto;
  max-height: 34%;
  min-width: 200px;
  display: flex;
  flex-direction: column;
  gap: 1px;
}
.sidebar.collapsed .space-list,
.sidebar.collapsed .task-list {
  min-width: 0;
}

.space-item {
  width: 100%;
  border: 0;
  background: transparent;
  border-radius: var(--r-md);
  padding: 6px 8px;
  text-align: left;
  cursor: pointer;
  display: flex;
  align-items: center;
  gap: 8px;
  transition: background var(--dur) var(--ease);
}
.space-item:hover {
  background: var(--panel-sunken);
}
.space-item.active {
  background: var(--brand-soft);
}
.avatar {
  width: 22px;
  height: 22px;
  flex: 0 0 auto;
  border-radius: var(--r-sm);
  background: var(--panel-sunken);
  color: var(--on-brand);
  font-size: var(--fs-xs);
  display: grid;
  place-items: center;
}
/* 侧栏折叠时只剩头像：按 id 散列上色，一眼能分出是哪个工程 */
.space-actions {
  flex: 0 0 auto;
  display: none;
  align-items: center;
  gap: 4px;
}
.space-item:hover .space-actions {
  display: flex;
}
.space-item:hover .space-time {
  display: none;
}
.mini {
  height: 20px;
  padding: 0 6px;
  border: 1px solid var(--line);
  border-radius: var(--r-sm);
  background: var(--panel);
  color: var(--text-2);
  font-size: var(--fs-xs);
  cursor: pointer;
}
.mini:hover {
  border-color: var(--brand-line);
  color: var(--brand);
}
.mini.danger {
  border-color: var(--danger-line);
  color: var(--danger-text);
  background: var(--danger-soft);
}
.mini.danger:hover {
  border-color: var(--danger);
  color: var(--danger);
}
.search {
  margin: 0 8px 6px;
  width: calc(100% - 16px);
  height: 26px;
  font-size: var(--fs-xs);
}
.sidebar.collapsed .search,
.sidebar.collapsed .space-actions {
  display: none;
}
.rename {
  height: 24px;
  font-size: var(--fs-sm);
  padding: 0 6px;
}
.space-main {
  flex: 1;
  min-width: 0;
  display: flex;
  align-items: baseline;
  gap: 6px;
}
.space-title {
  flex: 1;
  min-width: 0;
  font-size: var(--fs-sm);
  color: var(--text);
  font-weight: 500;
}
.space-time {
  flex: 0 0 auto;
  font-size: var(--fs-xs);
  color: var(--muted);
}
.space-empty {
  font-size: var(--fs-xs);
  color: var(--muted);
  padding: 10px 8px;
}

.task-label {
  border-top: 1px solid var(--line);
  margin-top: var(--sp-2);
  padding-top: var(--sp-3);
}
.task-list {
  flex: 1 1 auto;
  min-height: 0;
  min-width: 200px;
  padding-bottom: 4px;
  display: flex;
  flex-direction: column;
  gap: 1px;
}
.task-item {
  width: 100%;
  border: 0;
  background: transparent;
  border-radius: var(--r-md);
  padding: 7px 8px;
  text-align: left;
  cursor: pointer;
  display: flex;
  align-items: flex-start;
  gap: 8px;
  transition: background var(--dur) var(--ease);
}
.task-item:hover {
  background: var(--panel-sunken);
}
.task-item.active {
  background: var(--brand-soft);
}
.task-no {
  flex: 0 0 auto;
  width: 20px;
  height: 20px;
  margin-top: 1px;
  border-radius: var(--r-sm);
  display: grid;
  place-items: center;
  font-size: var(--fs-xs);
  color: var(--brand);
  background: var(--brand-soft);
}
.task-item.active .task-no {
  background: var(--brand);
  color: var(--on-brand);
}
.task-swatch {
  flex: 0 0 auto;
  width: 4px;
  height: 20px;
  margin-top: 1px;
  border-radius: var(--r-full);
}
.route-toggle {
  margin-left: auto;
  padding: 1px 8px;
  border: 1px solid var(--line);
  border-radius: var(--r-full);
  background: var(--panel-soft);
  color: var(--text-2);
  font-size: var(--fs-xs);
  cursor: pointer;
}
.route-toggle:hover {
  border-color: var(--brand-line);
  color: var(--brand);
}
.task-body {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 3px;
}
.task-head {
  display: flex;
  align-items: baseline;
  gap: 5px;
  min-width: 0;
}
.task-title {
  flex: 1;
  min-width: 0;
  font-size: var(--fs-sm);
  color: var(--text);
  font-weight: 500;
}
.task-meta {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: var(--fs-xs);
  color: var(--muted);
  min-width: 0;
}
.task-kind {
  flex: 0 0 auto;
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
  color: var(--ok-text);
}
.task-state.pending {
  color: var(--warn-text);
}
.task-state.fail {
  color: var(--danger-text);
}
</style>
