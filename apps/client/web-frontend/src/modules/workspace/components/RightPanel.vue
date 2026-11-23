<template>
  <aside class="right-panel">
    <section class="block">
      <div class="block-head">
        <span>调度情况</span>
        <span v-if="mission.busy" class="tag warn">{{ busyText }}</span>
      </div>

      <div class="mini-grid">
        <div class="mini">
          <span class="mini-label">空域模型</span>
          <span class="mini-value ellipsis">{{ fleet.model?.name ?? '未加载' }}</span>
        </div>
        <div class="mini">
          <span class="mini-label">机队</span>
          <span class="mini-value">{{ fleet.uavs.length }} 架 · 待命 {{ fleet.readyCount }}</span>
        </div>
      </div>

      <div class="algo-row">
        <span class="algo-label">分配算法</span>
        <select v-model="mission.draft.allocationAlgorithm" class="select algo-select">
          <option value="hungarian">hungarian</option>
          <option value="auction">auction</option>
          <option value="cw">cw</option>
          <option value="de">de</option>
        </select>
      </div>

      <div v-if="mission.lastAction" class="action" :class="mission.lastAction.status">
        <div class="action-top">
          <span class="dot" :class="mission.lastAction.status === 'ok' ? 'ok' : 'danger'"></span>
          <span class="action-title">{{ mission.lastAction.title }}</span>
          <span class="action-time mono">{{ fmtTime(mission.lastAction.ts) }}</span>
        </div>
        <div class="action-detail">{{ mission.lastAction.detail }}</div>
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
        </div>
        <div class="metric">
          <span>高度</span>
          <b>{{ mission.routeStats.alt || '—' }} m</b>
        </div>
      </div>

      <div v-if="mission.activeRoute" class="alloc-line">
        <span class="tag ok">{{ mission.activeRoute.algorithm }}</span>
        1 架 · {{ mission.routeStats?.stops ?? 0 }} 个停靠点
        <span v-if="mission.activeRoute.returnHome" class="tag warn">含返航</span>
      </div>

      <div v-else-if="mission.allocation" class="alloc-line">
        <span class="tag ok">{{ mission.allocation.algorithm_used }}</span>
        已分配 {{ mission.allocation.allocations.length }} 条
        <span v-if="mission.allocation.unassigned_tasks.length" class="tag danger">
          未分配 {{ mission.allocation.unassigned_tasks.length }}
        </span>
      </div>

      <div v-if="mission.mapNotice" class="clearance mono">{{ mission.mapNotice }}</div>
    </section>

    <section class="block fleet-block">
      <div class="block-head">
        <span>无人机状态</span>
        <div class="head-actions">
          <button class="link" @click="$emit('add-uav')">加入</button>
          <button class="link" @click="$emit('refresh-fleet')">刷新</button>
        </div>
      </div>
      <div class="fleet-list">
        <button
          v-for="uav in fleet.uavs"
          :key="uav.id"
          class="fleet-item"
          :class="{ active: uav.id === fleet.selectedUavId }"
          @click="fleet.selectedUavId = uav.id"
        >
          <span class="dot" :class="statusDot(uav.status)"></span>
          <span class="fleet-id ellipsis">{{ uav.id }}</span>
          <span class="tag" :class="statusTag(uav.status)">{{ STATUS_TEXT[uav.status] ?? uav.status }}</span>
          <span class="battery">
            <i><em :style="{ width: batteryPct(uav.battery) + '%' }"></em></i>
            <span class="mono">{{ Math.round(uav.battery) }}</span>
          </span>
          <span class="edit" title="更改无人机" @click.stop="$emit('edit-uav', uav.id)">
            <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
              <path d="M4 20h4L20 8l-4-4L4 16v4Z" stroke-linejoin="round" />
            </svg>
          </span>
        </button>
        <div v-if="fleet.uavs.length === 0" class="empty">未读到无人机</div>
      </div>
    </section>

    <section class="chat">
      <div class="block-head chat-head">
        <span>对话</span>
        <span class="chat-model ellipsis">{{ mission.parseResult?.model ?? '自然语言 → 任务 / 航线' }}</span>
      </div>

      <div ref="scrollRef" class="messages">
        <div v-if="session.messages.length === 0" class="welcome">
          <div class="welcome-title">直接说要做什么</div>
          <div class="welcome-sub">话里的地名会查 POI 库，再调规划 / 分配接口。</div>
          <button v-for="example in examples" :key="example" class="example" @click="sendExample(example)">
            {{ example }}
          </button>
        </div>

        <div
          v-for="msg in session.messages"
          :key="msg.id"
          class="msg"
          :class="[msg.role, msg.kind]"
        >
          <div class="bubble">
            <div class="bubble-text">{{ msg.text }}</div>
            <div v-if="msg.meta" class="bubble-meta">
              <span v-if="msg.meta.distance !== undefined">{{ fmtDistance(Number(msg.meta.distance)) }}</span>
              <span v-if="msg.meta.duration !== undefined">{{ fmtDuration(Number(msg.meta.duration)) }}</span>
              <span v-if="msg.meta.waypoints !== undefined">{{ msg.meta.waypoints }} 航点</span>
              <span v-if="msg.meta.allocations !== undefined">{{ msg.meta.allocations }} 条分配</span>
            </div>
          </div>
          <div class="msg-time mono">{{ fmtTime(msg.ts) }}</div>
        </div>

        <div v-if="mission.chatBusy" class="msg assistant">
          <div class="bubble typing"><span></span><span></span><span></span></div>
        </div>
      </div>

      <div class="composer">
        <textarea
          v-model="input"
          class="composer-input"
          rows="2"
          placeholder="例如：从布达拉宫飞往八廓街，高度 80 米"
          @keydown.enter.exact.prevent="send"
        ></textarea>
        <div class="composer-foot">
          <span class="hint">Enter 发送 · Shift+Enter 换行</span>
          <button class="btn primary send" :disabled="mission.chatBusy || !input.trim()" @click="send">
            发送
          </button>
        </div>
      </div>
    </section>
  </aside>
</template>

<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue';
import { useSessionStore } from '../stores/session';
import { useFleetStore } from '../stores/fleet';
import { useMissionStore } from '../stores/mission';
import { fmtDistance, fmtDuration, fmtTime, STATUS_TEXT } from '../lib/format';

defineEmits<{
  'add-uav': [];
  'edit-uav': [id: string];
  'refresh-fleet': [];
}>();

const session = useSessionStore();
const fleet = useFleetStore();
const mission = useMissionStore();

const input = ref('');
const scrollRef = ref<HTMLElement | null>(null);

const examples = [
  '从布达拉宫飞往八廓街，高度 80 米',
  '派三架无人机去大昭寺',
];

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

function statusDot(status: string) {
  if (status === 'idle') return 'ok';
  if (status === 'in_flight' || status === 'assigned') return 'warn';
  if (status === 'maintenance' || status === 'offline') return 'danger';
  return '';
}

function statusTag(status: string) {
  if (status === 'in_flight') return 'ok';
  if (status === 'assigned') return 'warn';
  if (status === 'maintenance' || status === 'offline') return 'danger';
  return '';
}

function batteryPct(value: number) {
  const max = Math.max(1, ...fleet.uavs.map((u) => u.battery));
  return Math.min(100, Math.round((value / max) * 100));
}

function scrollToBottom() {
  void nextTick(() => {
    const el = scrollRef.value;
    if (el) el.scrollTop = el.scrollHeight;
  });
}

watch(() => session.messages.length, scrollToBottom);
watch(() => mission.chatBusy, scrollToBottom);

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
  width: 372px;
  flex: 0 0 372px;
  height: 100%;
  background: var(--panel);
  border-left: 1px solid var(--line);
  display: flex;
  flex-direction: column;
  min-height: 0;
}
.block {
  padding: 12px 14px;
  border-bottom: 1px solid var(--line);
}
.block-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-size: 11.5px;
  font-weight: 600;
  color: var(--text-2);
  margin-bottom: 8px;
}
.mini-grid {
  display: grid;
  grid-template-columns: 1fr;
  gap: 6px;
}
.algo-row {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-top: 6px;
}
.algo-label {
  flex: 0 0 auto;
  font-size: 11px;
  color: var(--muted);
}
.algo-select {
  height: 26px;
  width: auto;
  min-width: 96px;
  flex: 0 0 auto;
  font-size: 11.5px;
  padding: 0 6px;
}
.mini {
  background: var(--panel-soft);
  border: 1px solid var(--line);
  border-radius: 9px;
  padding: 7px 9px;
  display: flex;
  flex-direction: row;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  min-width: 0;
}
.mini-label {
  font-size: 10px;
  color: var(--muted);
}
.mini-value {
  font-size: 11.5px;
  font-weight: 500;
  text-align: right;
  min-width: 0;
}
.action {
  margin-top: 9px;
  border: 1px solid var(--line);
  border-radius: 9px;
  padding: 8px 9px;
  background: #fff;
}
.action.ok {
  border-color: #c7ead4;
  background: #f7fdf9;
}
.action.fail {
  border-color: #fecaca;
  background: #fff7f7;
}
.action-top {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 11.5px;
}
.action-title {
  font-weight: 600;
}
.action-time {
  margin-left: auto;
  font-size: 10px;
  color: var(--muted);
}
.action-detail {
  margin-top: 4px;
  font-size: 11px;
  color: var(--text-2);
  line-height: 1.5;
}
.metrics {
  display: grid;
  grid-template-columns: repeat(4, 1fr);
  gap: 6px;
  margin-top: 9px;
}
.metric {
  background: var(--panel-soft);
  border-radius: 8px;
  padding: 6px 7px;
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.metric span {
  font-size: 9.5px;
  color: var(--muted);
}
.metric b {
  font-size: 11.5px;
  font-weight: 600;
}
.alloc-line {
  margin-top: 8px;
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 11px;
  color: var(--text-2);
}
.clearance {
  margin-top: 8px;
  font-size: 10.5px;
  color: var(--muted);
}
.fleet-block {
  padding-bottom: 8px;
}
.head-actions {
  display: flex;
  gap: 10px;
}
.link {
  border: 0;
  background: transparent;
  color: var(--brand);
  font-size: 11px;
  cursor: pointer;
  padding: 0;
}
.fleet-list {
  max-height: 148px;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.fleet-item {
  display: flex;
  align-items: center;
  gap: 7px;
  width: 100%;
  border: 0;
  background: transparent;
  border-radius: 8px;
  padding: 5px 6px;
  cursor: pointer;
  text-align: left;
}
.fleet-item:hover {
  background: var(--panel-soft);
}
.fleet-item.active {
  background: var(--brand-soft);
}
.fleet-id {
  flex: 1;
  font-size: 11.5px;
  min-width: 0;
}
.battery {
  display: flex;
  align-items: center;
  gap: 4px;
  width: 70px;
}
.battery i {
  flex: 1;
  height: 4px;
  border-radius: 2px;
  background: #e8edf5;
  overflow: hidden;
}
.battery em {
  display: block;
  height: 100%;
  background: var(--ok);
  border-radius: 2px;
}
.battery .mono {
  font-size: 9.5px;
  color: var(--muted);
}
.edit {
  color: var(--muted);
  display: grid;
  place-items: center;
  width: 18px;
  height: 18px;
  border-radius: 5px;
}
.edit:hover {
  background: rgba(15, 23, 42, 0.07);
  color: var(--text);
}
.empty {
  font-size: 11px;
  color: var(--muted);
  padding: 6px;
}
.chat {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
  background: #fcfdff;
}
.chat-head {
  padding: 10px 14px 8px;
  margin: 0;
  border-bottom: 1px solid var(--line);
}
.chat-model {
  font-size: 9.5px;
  font-weight: 400;
  color: var(--muted);
  max-width: 200px;
}
.messages {
  flex: 1;
  overflow-y: auto;
  padding: 12px 14px;
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.welcome {
  border: 1px dashed var(--line-strong);
  border-radius: 10px;
  padding: 12px;
  display: flex;
  flex-direction: column;
  gap: 7px;
  background: #fff;
}
.welcome-title {
  font-size: 12px;
  font-weight: 600;
}
.welcome-sub {
  font-size: 11px;
  color: var(--muted);
  line-height: 1.5;
}
.example {
  text-align: left;
  border: 1px solid var(--line);
  border-radius: 8px;
  background: var(--panel-soft);
  padding: 6px 8px;
  font-size: 11px;
  color: var(--text-2);
  cursor: pointer;
}
.example:hover {
  border-color: rgba(37, 99, 235, 0.35);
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
  border-radius: 10px;
  font-size: 12px;
  line-height: 1.55;
  white-space: pre-wrap;
  word-break: break-word;
}
.user .bubble {
  background: var(--brand);
  color: #fff;
  border-bottom-right-radius: 3px;
}
.assistant .bubble {
  background: #fff;
  border: 1px solid var(--line);
  border-bottom-left-radius: 3px;
}
.assistant.error .bubble {
  border-color: #fecaca;
  background: #fff7f7;
  color: #991b1b;
}
.assistant.info .bubble {
  background: #f8fafc;
}
.bubble-meta {
  display: flex;
  gap: 8px;
  margin-top: 5px;
  padding-top: 5px;
  border-top: 1px solid rgba(15, 23, 42, 0.06);
  font-size: 10px;
  color: var(--muted);
}
.msg-time {
  font-size: 9px;
  color: #aab3c0;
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
  background: #94a3b8;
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
  padding: 9px 12px 10px;
  background: #fff;
}
.composer-input {
  width: 100%;
  resize: none;
  border: 1px solid var(--line);
  border-radius: 9px;
  padding: 7px 9px;
  font-size: 12px;
  line-height: 1.5;
  outline: none;
  background: var(--panel-soft);
}
.composer-input:focus {
  border-color: rgba(37, 99, 235, 0.5);
  background: #fff;
}
.composer-foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-top: 7px;
}
.hint {
  font-size: 9.5px;
  color: var(--muted);
}
.send {
  height: 27px;
  padding: 0 14px;
}
</style>
