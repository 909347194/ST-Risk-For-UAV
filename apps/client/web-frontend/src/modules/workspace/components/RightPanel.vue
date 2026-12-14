<template>
  <aside class="right-panel" :class="{ floating, open }">
    <!-- 状态条：任何标签页下都能一眼看到模型 / 机队 / 忙碌态 -->
    <div class="status-strip">
      <div class="strip-item">
        <span class="strip-label">空域</span>
        <span class="strip-value ellipsis" :title="fleet.model?.name">{{ fleet.model?.name ?? '未加载' }}</span>
      </div>
      <div class="strip-item">
        <span class="strip-label">机队</span>
        <span class="strip-value">{{ fleet.uavs.length }} 架 · 待命 {{ fleet.readyCount }}</span>
      </div>
      <span v-if="mission.busy" class="tag warn">{{ busyText }}</span>
      <button v-if="floating" class="icon-btn sm" title="关闭面板" aria-label="关闭面板" @click="$emit('close')">
        ×
      </button>
    </div>

    <div class="tabs" role="tablist">
      <button
        v-for="tab in tabs"
        :key="tab.key"
        role="tab"
        :aria-selected="ui.panelTab === tab.key"
        :class="{ active: ui.panelTab === tab.key }"
        @click="ui.panelTab = tab.key"
      >
        {{ tab.label }}
        <span v-if="tab.key === 'fleet'" class="tab-count">{{ fleet.uavs.length }}</span>
        <span v-if="tab.key === 'dispatch' && mission.routeStats" class="tab-dot"></span>
      </button>
    </div>

    <!-- 对话 -->
    <section v-if="ui.panelTab === 'chat'" class="tab-body chat">
      <div ref="scrollRef" class="messages scroll-y">
        <div v-if="session.messages.length === 0" class="welcome">
          <div class="welcome-title">直接说要做什么</div>
          <div class="welcome-sub">话里的地名会查 POI 库，再调规划 / 分配接口。</div>
          <button v-for="example in examples" :key="example" class="example" @click="sendExample(example)">
            {{ example }}
          </button>
        </div>

        <div v-for="msg in session.messages" :key="msg.id" class="msg" :class="[msg.role, msg.kind]">
          <div class="bubble">
            <div class="bubble-text">{{ msg.text }}</div>
            <div v-if="msg.meta" class="bubble-meta">
              <span v-if="msg.meta.distance !== undefined">{{ fmtDistance(Number(msg.meta.distance)) }}</span>
              <span v-if="msg.meta.duration !== undefined">{{ fmtDuration(Number(msg.meta.duration)) }}</span>
              <span v-if="msg.meta.waypoints !== undefined">
                {{ msg.meta.waypoints }} 航点<template
                  v-if="msg.meta.distance !== undefined && fmtSpacing(Number(msg.meta.distance), Number(msg.meta.waypoints)) !== '—'"
                > · 点距 {{ fmtSpacing(Number(msg.meta.distance), Number(msg.meta.waypoints)) }}</template>
              </span>
              <span v-if="msg.meta.allocations !== undefined">{{ msg.meta.allocations }} 条分配</span>
            </div>
          </div>
          <div class="msg-time mono">{{ fmtTime(msg.ts) }}</div>
        </div>

        <!-- 逐条规划进度：长航段单条要几十秒，只显示「规划中」用户会以为卡死 -->
        <div v-if="mission.planProgress" class="plan-progress">
          <div class="pp-head">
            <span class="pp-title">规划中 {{ planDone }}/{{ planJobs.length }}</span>
            <span class="pp-meta mono">
              已等 {{ fmtElapsed(planElapsed) }}
              <template v-if="planRemain > 1000"> · 预计还需 ~{{ fmtElapsed(planRemain) }}</template>
            </span>
          </div>
          <div class="pp-bar"><div class="pp-fill" :style="{ width: planPct + '%' }"></div></div>
          <div class="pp-list">
            <div v-for="(job, i) in planJobs" :key="i" class="pp-item" :class="job.status">
              <span class="pp-dot"></span>
              <span class="pp-label" :title="job.label">{{ job.label }}</span>
              <span class="pp-state mono">
                {{ job.status === 'running' ? fmtElapsed(now - job.startedAt)
                  : job.status === 'done' ? fmtElapsed(job.elapsedMs)
                  : job.status === 'failed' ? '失败' : '等待' }}
              </span>
            </div>
          </div>
        </div>

        <div v-if="mission.chatBusy" class="msg assistant">
          <div class="bubble typing"><span></span><span></span><span></span></div>
        </div>
      </div>

      <div class="composer">
        <textarea
          v-model="input"
          class="textarea composer-input"
          rows="2"
          placeholder="例如：从布达拉宫飞往八廓街，高度 80 米"
          @keydown.enter.exact.prevent="send"
        ></textarea>
        <div class="composer-foot">
          <span class="hint">Enter 发送 · Shift+Enter 换行</span>
          <!-- 长任务（实测 18–63 s）给一个出口：干等最容易让人以为卡死 -->
          <button
            v-if="mission.canCancel"
            class="btn sm cancel"
            title="中断当前这次规划 / 分配，不保留半成品"
            @click="mission.cancelRunning()"
          >
            取消
          </button>
          <button class="btn primary sm send" :disabled="mission.chatBusy || !input.trim()" @click="send">
            发送
          </button>
        </div>
      </div>
    </section>

    <!-- 调度 -->
    <section v-else-if="ui.panelTab === 'dispatch'" class="tab-body dispatch scroll-y">
      <div class="block">
        <div class="block-head">
          <span>航线指标</span>
          <span v-if="mission.activeRoute" class="tag ok">{{ mission.activeRoute.algorithm }}</span>
        </div>
        <div v-if="mission.routeStats" class="metrics">
          <div class="metric">
            <span>航程</span>
            <b>{{ fmtDistance(mission.routeStats.distance) }}</b>
          </div>
          <div class="metric">
            <span>预计</span>
            <b>{{ fmtDuration(mission.routeStats.duration) }}</b>
          </div>
          <div class="metric">
            <span>航点</span>
            <b>{{ mission.routeStats.waypoints }}</b>
            <!-- 航点数被规划库钉死成"每段 60 个"，光看数字读不出远近；点距才有信息量 -->
            <em class="metric-sub">点距 {{ fmtSpacing(mission.routeStats.distance, mission.routeStats.waypoints) }}</em>
          </div>
          <div class="metric">
            <span>高度</span>
            <b>{{ mission.routeStats.alt || '—' }} m</b>
          </div>
        </div>
        <div v-else class="empty">还没有航线：在对话里说一句话，或用「工具 → 规划」</div>

        <div v-if="mission.activeRoute" class="alloc-line">
          <span>1 架 · {{ mission.routeStats?.stops ?? 0 }} 个停靠点</span>
          <span v-if="mission.activeRoute.returnHome" class="tag warn">含返航</span>
        </div>
        <div v-else-if="mission.allocation" class="alloc-line">
          <span class="tag ok">{{ algoLabel(mission.allocation.algorithm_used) }}</span>
          <span>已分配 {{ mission.allocation.allocations.length }} 条</span>
          <span v-if="mission.allocation.unassigned_tasks.length" class="tag danger">
            未分配 {{ mission.allocation.unassigned_tasks.length }}
          </span>
        </div>

        <div v-if="mission.mapNotice" class="clearance mono">{{ mission.mapNotice }}</div>

        <!-- 风险评估是系统的核心卖点，以前只藏在默认关闭的工具抽屉里，还得手抄坐标 -->
        <div class="risk-entry">
          <button class="btn sm" @click="ui.openTool('risk')">风险评估</button>
          <span class="hint">按当前任务预填无人机与位置</span>
        </div>
        <div v-if="riskSummary" class="risk-line">
          <span class="tag" :class="riskSummary.pass ? 'ok' : 'danger'">{{ riskSummary.pass ? '通过' : '未通过' }}</span>
          <span class="tag" :class="riskSummary.tone">风险 {{ riskSummary.levelText }}</span>
          <span class="mono">综合 {{ riskSummary.overall }}%</span>
        </div>
      </div>

      <div class="block">
        <div class="block-head">
          <span>分配算法</span>
          <span class="head-count">系统自动</span>
        </div>
        <p class="algo-note">
          一架机一趟优先；任务比机多时自动改用串飞，飞不动的点如实列入未分配。
          <span v-if="mission.allocation">本次用的是 {{ algoLabel(mission.allocation.algorithm_used) }}。</span>
        </p>
      </div>

      <div class="block">
        <div class="block-head">
          <span>最近操作</span>
          <span class="head-count">{{ recentEvents.length }}</span>
        </div>
        <div v-if="mission.lastAction" class="action" :class="mission.lastAction.status">
          <div class="action-top">
            <span class="dot" :class="mission.lastAction.status === 'ok' ? 'ok' : 'danger'"></span>
            <span class="action-title">{{ mission.lastAction.title }}</span>
            <span class="action-time mono">{{ fmtTime(mission.lastAction.ts) }}</span>
          </div>
          <div class="action-detail">{{ mission.lastAction.detail }}</div>
        </div>
        <div v-if="recentEvents.length" class="event-list">
          <div v-for="(event, index) in recentEvents" :key="index" class="event-row">
            <span class="dot" :class="event.status === 'ok' ? 'ok' : 'danger'"></span>
            <span class="event-action ellipsis">{{ event.action }}</span>
            <span class="event-detail ellipsis">{{ event.detail }}</span>
            <span class="event-time mono">{{ fmtTime(event.ts) }}</span>
          </div>
        </div>
        <div v-else-if="!mission.lastAction" class="empty">暂无操作记录</div>
      </div>
    </section>

    <!-- 机队 -->
    <section v-else class="tab-body fleet scroll-y">
      <div class="block-head fleet-head">
        <span>无人机 · {{ fleet.uavs.length }} 架</span>
        <div class="head-actions">
          <button class="link" @click="$emit('add-uav')">加入</button>
          <button class="link" :disabled="fleet.loading" @click="$emit('refresh-fleet')">刷新</button>
        </div>
      </div>

      <div v-if="fleet.loading && fleet.uavs.length === 0" class="fleet-skeleton">
        <div v-for="n in 4" :key="n" class="skeleton row-skeleton"></div>
      </div>

      <div v-else class="fleet-list">
        <button
          v-for="uav in fleet.uavs"
          :key="uav.id"
          class="fleet-item"
          :class="{ active: uav.id === fleet.selectedUavId }"
          @click="fleet.selectedUavId = uav.id"
        >
          <span class="dot" :class="statusMeta(uav.status).tone"></span>
          <span class="fleet-id ellipsis">{{ uav.id }}</span>
          <span class="tag" :class="statusMeta(uav.status).tone">{{ statusMeta(uav.status).text }}</span>
          <span class="capacity mono" title="电池容量（不是剩余电量）">{{ Math.round(uav.battery) }} Wh</span>
          <span
            class="edit"
            role="button"
            tabindex="0"
            title="更改无人机"
            aria-label="更改无人机"
            @click.stop="$emit('edit-uav', uav.id)"
            @keydown.enter.stop="$emit('edit-uav', uav.id)"
          >
            <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
              <path d="M4 20h4L20 8l-4-4L4 16v4Z" stroke-linejoin="round" />
            </svg>
          </span>
        </button>
        <div v-if="fleet.uavs.length === 0" class="empty">未读到无人机</div>
      </div>
    </section>
  </aside>
</template>

<script setup lang="ts">
import { computed, nextTick, onUnmounted, ref, watch } from 'vue';
import { useSessionStore } from '../stores/session';
import { useFleetStore } from '../stores/fleet';
import { useMissionStore } from '../stores/mission';
import { useUiStore, type PanelTab } from '../stores/ui';
import { fmtDistance, fmtDuration, fmtSpacing, fmtTime, RISK_TEXT, statusMeta } from '../lib/format';

defineProps<{ floating: boolean; open: boolean }>();
defineEmits<{
  'add-uav': [];
  'edit-uav': [id: string];
  'refresh-fleet': [];
  close: [];
}>();

const session = useSessionStore();
const fleet = useFleetStore();
const mission = useMissionStore();
const ui = useUiStore();

const input = ref('');
const scrollRef = ref<HTMLElement | null>(null);

// ── 逐条规划进度 ──────────────────────────────────────────
// 长航段单条要几十秒，界面上必须能看到"第几条、等了多久、还差多少"
const now = ref(Date.now());
let ppTicker: number | null = null;
watch(
  () => mission.planProgress,
  (progress) => {
    if (progress && ppTicker === null) {
      now.value = Date.now();
      ppTicker = window.setInterval(() => {
        now.value = Date.now();
      }, 250);
    } else if (!progress && ppTicker !== null) {
      window.clearInterval(ppTicker);
      ppTicker = null;
    }
  },
  { immediate: true },
);
onUnmounted(() => {
  if (ppTicker !== null) window.clearInterval(ppTicker);
});

const planJobs = computed(() => mission.planProgress?.items ?? []);
const planDone = computed(
  () => planJobs.value.filter((j) => j.status === 'done' || j.status === 'failed').length,
);
const planPct = computed(() =>
  planJobs.value.length ? Math.round((planDone.value / planJobs.value.length) * 100) : 0,
);
const planElapsed = computed(() =>
  mission.planProgress ? now.value - mission.planProgress.startedAt : 0,
);
const planRemain = computed(() => {
  const progress = mission.planProgress;
  if (!progress) return 0;
  const running = progress.items.find((j) => j.status === 'running');
  const pending = progress.items
    .filter((j) => j.status === 'pending')
    .reduce((sum, j) => sum + j.estimatedMs, 0);
  const current = running ? Math.max(0, running.estimatedMs - (now.value - running.startedAt)) : 0;
  return current + pending;
});

function fmtElapsed(ms: number): string {
  const total = Math.max(0, Math.round(ms / 1000));
  if (total < 60) return `${total} 秒`;
  return `${Math.floor(total / 60)} 分 ${String(total % 60).padStart(2, '0')} 秒`;
}

const tabs: Array<{ key: PanelTab; label: string }> = [
  { key: 'chat', label: '对话' },
  { key: 'dispatch', label: '调度' },
  { key: 'fleet', label: '机队' },
];

const examples = ['从布达拉宫飞往八廓街，高度 80 米', '派三架无人机去大昭寺'];

const busyText = computed(() => {
  const map: Record<string, string> = {
    plan: '规划中',
    parse: '解析中',
    allocate: '分配中',
    adapt: '评估中',
    risk: '评估中',
    monitor: '查询中',
  };
  return map[mission.busy] ?? '处理中';
});

/** 最近 8 条落盘的操作日志（倒序，最新在上） */
const recentEvents = computed(() => [...session.events].slice(-8).reverse());

/** 最近一次风险评估结论：评估完在调度页就能看到，不用再回工具抽屉翻 */
const riskSummary = computed(() => {
  const data = mission.risk as
    | {
        assessment?: { risk_level: string; overall_score: number };
        pass_check?: boolean;
      }
    | null;
  const a = data?.assessment;
  if (!a) return null;
  return {
    pass: Boolean(data?.pass_check),
    levelText: RISK_TEXT[a.risk_level] ?? a.risk_level,
    tone: a.risk_level === 'low' ? 'ok' : a.risk_level === 'high' || a.risk_level === 'critical' ? 'danger' : 'warn',
    overall: Math.round(a.overall_score * 100),
  };
});

/** 算法代号 → 中文名：界面上不给用户选算法，只交代「系统这次用了什么」 */
const ALGO_LABEL: Record<string, string> = {
  auto: '自动',
  hungarian: '匈牙利（一架一趟）',
  auction: '拍卖',
  cw: '串飞合并（Clarke-Wright）',
  de: '串飞（差分进化）',
  locked: '按你的指派锁定',
};
const algoLabel = (key?: string) => (key ? ALGO_LABEL[key] ?? key : '自动');

function scrollToBottom() {
  void nextTick(() => {
    const el = scrollRef.value;
    if (el) el.scrollTop = el.scrollHeight;
  });
}

watch(() => session.messages.length, scrollToBottom);
watch(() => mission.chatBusy, scrollToBottom);
watch(
  () => ui.panelTab,
  (tab) => {
    if (tab === 'chat') scrollToBottom();
  },
);

function send() {
  const text = input.value.trim();
  if (!text || mission.chatBusy) return;
  input.value = '';
  void mission.sendInstruction(text);
}

function sendExample(text: string) {
  input.value = text;
  send();
}
</script>

<style scoped>
.right-panel {
  width: var(--right-w);
  flex: 0 0 var(--right-w);
  height: 100%;
  background: var(--panel);
  border-left: 1px solid var(--line);
  display: flex;
  flex-direction: column;
  min-height: 0;
}
/* 窄屏：右栏改成浮层，默认收起，由顶栏「面板」按钮开关 */
.right-panel.floating {
  position: fixed;
  top: var(--topbar-h);
  right: 0;
  bottom: 0;
  z-index: 30;
  box-shadow: var(--shadow-lg);
  transform: translateX(100%);
  transition: transform 0.22s var(--ease);
}
.right-panel.floating.open {
  transform: translateX(0);
}

.status-strip {
  display: flex;
  align-items: center;
  gap: var(--sp-3);
  padding: 10px 14px;
  border-bottom: 1px solid var(--line);
  background: var(--panel-soft);
}
.strip-item {
  display: flex;
  align-items: baseline;
  gap: 6px;
  min-width: 0;
  flex: 1 1 0;
}
.strip-label {
  flex: 0 0 auto;
  font-size: var(--fs-xs);
  color: var(--muted);
}
.strip-value {
  min-width: 0;
  font-size: var(--fs-xs);
  color: var(--text-2);
}

.tabs {
  display: flex;
  gap: 2px;
  padding: 6px 10px;
  border-bottom: 1px solid var(--line);
}
.tabs button {
  flex: 1 1 0;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 5px;
  height: 28px;
  border: 0;
  border-radius: var(--r-md);
  background: transparent;
  color: var(--text-2);
  font-size: var(--fs-sm);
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
.tab-count {
  font-size: var(--fs-xs);
  line-height: 1;
  padding: 2px 5px;
  border-radius: var(--r-full);
  background: var(--panel-sunken);
  color: var(--text-2);
}
.tabs button.active .tab-count {
  background: rgba(37, 99, 235, 0.14);
  color: var(--brand);
}
.tab-dot {
  width: 5px;
  height: 5px;
  border-radius: 50%;
  background: var(--ok);
}

.tab-body {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
}
.block {
  padding: var(--sp-3) 14px;
  border-bottom: 1px solid var(--line);
}
.block:last-child {
  border-bottom: 0;
}
.block-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--sp-2);
  font-size: var(--fs-xs);
  font-weight: 600;
  color: var(--text-2);
  margin-bottom: var(--sp-2);
}
.head-count {
  font-weight: 400;
  color: var(--muted);
}
.head-actions {
  display: flex;
  gap: 10px;
}

.metrics {
  display: grid;
  grid-template-columns: repeat(4, 1fr);
  gap: 6px;
  align-items: start;
}
.metric {
  background: var(--panel-soft);
  border: 1px solid var(--line);
  border-radius: var(--r-md);
  padding: 6px 7px;
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}
.metric span {
  font-size: var(--fs-xs);
  color: var(--muted);
}
.metric b {
  font-size: var(--fs-sm);
  font-weight: 600;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.metric-sub {
  font-style: normal;
  font-size: var(--fs-xs);
  color: var(--muted);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.alloc-line {
  margin-top: var(--sp-2);
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
  font-size: var(--fs-xs);
  color: var(--text-2);
}
.clearance {
  margin-top: var(--sp-2);
  font-size: var(--fs-xs);
  color: var(--muted);
  word-break: break-word;
}
/* 风险评估入口：放在航线指标下面，和航线放在一起才像"主流程的一环" */
.risk-entry {
  margin-top: var(--sp-2);
  display: flex;
  align-items: center;
  gap: var(--sp-2);
}
.risk-entry .hint {
  font-size: var(--fs-xs);
  color: var(--muted);
}
.risk-line {
  margin-top: 6px;
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
  font-size: var(--fs-xs);
  color: var(--text-2);
}
.risk-line .mono {
  margin-left: auto;
}

/* 算法不给用户选，只说明系统怎么定的 */
.algo-note {
  margin: 6px 0 0;
  font-size: var(--fs-xs);
  line-height: 1.55;
  color: var(--muted);
}

.action {
  border: 1px solid var(--line);
  border-radius: var(--r-md);
  padding: 8px 9px;
  background: var(--panel);
}
.action.ok {
  border-color: var(--ok-line);
  background: var(--ok-soft);
}
.action.fail {
  border-color: var(--danger-line);
  background: var(--danger-soft);
}
.action-top {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: var(--fs-sm);
}
.action-title {
  font-weight: 600;
}
.action-time {
  margin-left: auto;
  font-size: var(--fs-xs);
  color: var(--muted);
}
.action-detail {
  margin-top: 4px;
  font-size: var(--fs-xs);
  color: var(--text-2);
  line-height: 1.5;
}
.event-list {
  margin-top: var(--sp-2);
  display: flex;
  flex-direction: column;
  gap: 1px;
}
.event-row {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 5px 6px;
  border-radius: var(--r-sm);
  font-size: var(--fs-xs);
  color: var(--text-2);
}
.event-row:hover {
  background: var(--panel-sunken);
}
.event-action {
  flex: 0 0 auto;
  max-width: 88px;
}
.event-detail {
  flex: 1;
  min-width: 0;
  color: var(--muted);
}
.event-time {
  flex: 0 0 auto;
  color: var(--muted);
}

/* 机队 */
.fleet-head {
  padding: var(--sp-3) 14px var(--sp-2);
  margin: 0;
}
.fleet-list {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 0 10px var(--sp-3);
}
.fleet-item {
  display: flex;
  align-items: center;
  gap: 8px;
  width: 100%;
  border: 1px solid transparent;
  background: transparent;
  border-radius: var(--r-md);
  padding: 7px 8px;
  cursor: pointer;
  text-align: left;
  transition: background var(--dur) var(--ease);
}
.fleet-item:hover {
  background: var(--panel-sunken);
}
.fleet-item.active {
  background: var(--brand-soft);
  border-color: var(--brand-line);
}
.fleet-id {
  flex: 1;
  min-width: 0;
  font-size: var(--fs-sm);
}
.capacity {
  flex: 0 0 auto;
  font-size: var(--fs-xs);
  color: var(--muted);
}
.edit {
  color: var(--muted);
  display: grid;
  place-items: center;
  width: 22px;
  height: 22px;
  flex: 0 0 auto;
  border-radius: var(--r-sm);
}
.edit:hover {
  background: rgba(15, 23, 42, 0.07);
  color: var(--text);
}
.fleet-skeleton {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 0 14px var(--sp-3);
}
.row-skeleton {
  height: 32px;
}

/* 对话 */
.chat {
  background: var(--panel);
}
/* 逐条规划进度 */
.plan-progress {
  margin: var(--sp-2) 0;
  padding: var(--sp-3);
  border: 1px solid var(--line);
  border-radius: var(--r-md);
  background: var(--panel);
}
.pp-head {
  display: flex;
  justify-content: space-between;
  gap: var(--sp-2);
  font-size: var(--fs-xs);
  color: var(--text-2);
}
.pp-title {
  font-weight: 600;
  color: var(--text);
}
.pp-meta {
  color: var(--muted);
  white-space: nowrap;
}
.pp-bar {
  height: 4px;
  margin: var(--sp-2) 0;
  background: var(--panel-sunken);
  border-radius: var(--r-full);
  overflow: hidden;
}
.pp-fill {
  height: 100%;
  background: var(--brand);
  transition: width 0.25s ease;
}
.pp-list {
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.pp-item {
  display: flex;
  align-items: center;
  gap: var(--sp-1);
  font-size: var(--fs-xs);
  color: var(--text-2);
}
.pp-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--line-strong);
  flex: none;
}
.pp-item.running .pp-dot {
  background: var(--brand);
}
.pp-item.done .pp-dot {
  background: var(--ok);
}
.pp-item.failed .pp-dot {
  background: var(--danger);
}
.pp-label {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.pp-state {
  color: var(--muted);
  white-space: nowrap;
}

.messages {
  flex: 1;
  padding: var(--sp-3) 14px;
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.welcome {
  border: 1px dashed var(--line-strong);
  border-radius: var(--r-lg);
  padding: var(--sp-3);
  display: flex;
  flex-direction: column;
  gap: 7px;
  background: var(--panel);
}
.welcome-title {
  font-size: var(--fs-sm);
  font-weight: 600;
}
.welcome-sub {
  font-size: var(--fs-xs);
  color: var(--muted);
  line-height: 1.5;
}
.example {
  text-align: left;
  border: 1px solid var(--line);
  border-radius: var(--r-md);
  background: var(--panel-soft);
  padding: 7px 9px;
  font-size: var(--fs-xs);
  color: var(--text-2);
  cursor: pointer;
  transition:
    border-color var(--dur) var(--ease),
    color var(--dur) var(--ease);
}
.example:hover {
  border-color: var(--brand-line);
  color: var(--brand);
}
.msg {
  display: flex;
  flex-direction: column;
  gap: 3px;
  max-width: 100%;
}
.msg.user {
  align-items: flex-end;
}
.msg.assistant {
  align-items: flex-start;
}
.bubble {
  max-width: 94%;
  padding: 8px 10px;
  border-radius: var(--r-lg);
  font-size: var(--fs-sm);
  line-height: 1.55;
  white-space: pre-wrap;
  word-break: break-word;
}
.user .bubble {
  background: var(--brand);
  color: var(--on-brand);
  border-bottom-right-radius: 3px;
}
.assistant .bubble {
  background: var(--panel);
  border: 1px solid var(--line);
  border-bottom-left-radius: 3px;
}
.assistant.error .bubble {
  border-color: var(--danger-line);
  background: var(--danger-soft);
  color: var(--danger-text);
}
.assistant.info .bubble {
  background: var(--panel-soft);
}
.bubble-meta {
  display: flex;
  gap: var(--sp-2);
  margin-top: 5px;
  padding-top: 5px;
  border-top: 1px solid rgba(15, 23, 42, 0.06);
  font-size: var(--fs-xs);
  color: var(--muted);
}
.msg-time {
  font-size: var(--fs-xs);
  color: var(--muted-soft);
}
.typing {
  display: flex;
  gap: 4px;
  align-items: center;
  height: 30px;
}
.typing span {
  width: 5px;
  height: 5px;
  border-radius: 50%;
  background: var(--muted-soft);
  animation: blink 1.2s infinite;
}
.typing span:nth-child(2) {
  animation-delay: 0.18s;
}
.typing span:nth-child(3) {
  animation-delay: 0.36s;
}
@keyframes blink {
  0%,
  80%,
  100% {
    opacity: 0.25;
  }
  40% {
    opacity: 1;
  }
}
.composer {
  border-top: 1px solid var(--line);
  padding: 10px 12px 12px;
  background: var(--panel);
}
.composer-input {
  background: var(--panel-soft);
}
.composer-input:focus {
  background: var(--panel);
}
.composer-foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-top: 7px;
}
.send {
  padding: 0 14px;
}
.cancel {
  padding: 0 12px;
  border-color: var(--danger-line);
  color: var(--danger-text);
  background: var(--danger-soft);
}
.cancel:hover {
  border-color: var(--danger);
  color: var(--danger);
}
</style>
