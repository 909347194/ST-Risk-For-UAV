<template>
  <header class="topbar">
    <div class="left">
      <button
        class="icon-btn"
        title="收起 / 展开侧栏"
        aria-label="收起或展开侧栏"
        @click="$emit('toggle-sidebar')"
      >
        <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8">
          <path d="M4 6h16M4 12h16M4 18h16" stroke-linecap="round" />
        </svg>
      </button>
      <div class="titles">
        <div class="title ellipsis" :title="session.title">{{ session.title }}</div>
        <div class="sub">
          <span class="mono" :title="`工程文件 ${session.current?.id}.uav`">#{{ session.shortHash }}</span>
          <span class="sep">·</span>
          <span>{{ session.saving ? '保存中…' : '已保存' }}</span>
        </div>
      </div>
    </div>

    <div class="right">
      <label class="model-pick">
        <span class="pick-label">空域</span>
        <select class="select sm" :value="fleet.modelId" @change="onModelChange">
          <option v-for="m in fleet.models" :key="m.id" :value="m.id">{{ m.name }}</option>
          <option v-if="fleet.models.length === 0" value="">未连接</option>
        </select>
      </label>

      <div class="health" :class="{ bad: !allOnline }" :title="healthTitle">
        <span class="dot" :class="fleet.nodeOnline ? 'ok' : 'danger'"></span>
        <span class="dot" :class="fleet.pythonOnline ? 'ok' : 'danger'"></span>
        <span class="health-text">{{ allOnline ? '服务正常' : '服务异常' }}</span>
      </div>

      <button class="btn" :disabled="fleet.loading" @click="$emit('refresh')">
        <span v-if="fleet.loading" class="spinner"></span>
        <svg v-else width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
          <path d="M21 12a9 9 0 1 1-3-6.7L21 8" stroke-linecap="round" />
          <path d="M21 3v5h-5" stroke-linecap="round" />
        </svg>
        刷新
      </button>

      <button
        v-if="compact"
        class="btn"
        :class="{ primary: panelOpen }"
        title="打开 / 关闭右侧面板"
        @click="$emit('toggle-panel')"
      >
        面板
      </button>

      <button class="btn primary" :class="{ on: toolsOpen }" @click="$emit('open-tools')">
        <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
          <path d="M4 7h10M18 7h2M4 17h2M10 17h10" stroke-linecap="round" />
          <circle cx="16" cy="7" r="2" />
          <circle cx="8" cy="17" r="2" />
        </svg>
        工具
      </button>
    </div>
  </header>
</template>

<script setup lang="ts">
import { computed } from 'vue';
import { useSessionStore } from '../stores/session';
import { useFleetStore } from '../stores/fleet';
import { useMissionStore } from '../stores/mission';

defineProps<{ compact: boolean; panelOpen: boolean; toolsOpen: boolean }>();
defineEmits<{
  'toggle-sidebar': [];
  'toggle-panel': [];
  'open-tools': [];
  refresh: [];
}>();

const session = useSessionStore();
const fleet = useFleetStore();
const mission = useMissionStore();

const allOnline = computed(() => fleet.nodeOnline && fleet.pythonOnline);
const healthTitle = computed(
  () =>
    `Node ${fleet.nodeOnline ? '在线' : '离线'} · Python ${fleet.pythonOnline ? '在线' : '离线'}`,
);

async function onModelChange(event: Event) {
  const id = (event.target as HTMLSelectElement).value;
  if (!id) return;
  await fleet.selectModel(id);
  await mission.persist();
}
</script>

<style scoped>
.topbar {
  height: var(--topbar-h);
  flex: 0 0 var(--topbar-h);
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 0 var(--sp-3) 0 var(--sp-2);
  background: var(--panel);
  border-bottom: 1px solid var(--line);
  gap: var(--sp-3);
}
.left {
  display: flex;
  align-items: center;
  gap: var(--sp-2);
  min-width: 0;
}
.titles {
  min-width: 0;
}
.title {
  font-size: var(--fs-md);
  font-weight: 600;
  max-width: 360px;
}
.sub {
  display: flex;
  align-items: center;
  gap: 5px;
  font-size: var(--fs-xs);
  color: var(--muted);
  margin-top: 1px;
}
.sep {
  opacity: 0.5;
}
.right {
  display: flex;
  align-items: center;
  gap: var(--sp-2);
}
.model-pick {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: var(--fs-xs);
  color: var(--muted);
}
.model-pick .select {
  width: 220px;
}
.health {
  display: flex;
  align-items: center;
  gap: 4px;
  height: 26px;
  padding: 0 8px;
  border-radius: var(--r-full);
  background: var(--panel-soft);
  border: 1px solid var(--line);
  font-size: var(--fs-xs);
  color: var(--text-2);
  white-space: nowrap;
}
.health.bad {
  border-color: var(--danger-line);
  background: var(--danger-soft);
  color: var(--danger-text);
}
.btn.on {
  box-shadow: var(--focus-ring);
}

@media (max-width: 1180px) {
  .pick-label,
  .health-text {
    display: none;
  }
  .model-pick .select {
    width: 168px;
  }
}
@media (max-width: 900px) {
  .model-pick {
    display: none;
  }
}
</style>
