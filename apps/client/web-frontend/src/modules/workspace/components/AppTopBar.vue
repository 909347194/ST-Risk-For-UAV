<template>
  <header class="topbar">
    <div class="left">
      <button class="icon-btn" title="收起/展开会话列表" @click="$emit('toggle-sidebar')">
        <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8">
          <path d="M4 6h16M4 12h16M4 18h16" stroke-linecap="round" />
        </svg>
      </button>
      <div class="titles">
        <div class="title ellipsis">{{ session.title }}</div>
        <div class="sub">
          <span class="mono">#{{ session.shortHash }}</span>
          <span class="sep">·</span>
          <span>{{ session.saving ? '保存中…' : '已落盘' }}</span>
          <span class="sep">·</span>
          <span class="mono">{{ session.current?.id }}.uav</span>
        </div>
      </div>
    </div>

    <div class="right">
      <label class="model-pick">
        <span>空域</span>
        <select class="select" :value="fleet.modelId" @change="onModelChange">
          <option v-for="m in fleet.models" :key="m.id" :value="m.id">{{ m.name }}</option>
          <option v-if="fleet.models.length === 0" value="">未连接</option>
        </select>
      </label>
      <div class="health">
        <span class="dot" :class="fleet.nodeOnline && fleet.pythonOnline ? 'ok' : 'danger'"></span>
        <span>{{ fleet.nodeOnline && fleet.pythonOnline ? '服务正常' : '服务异常' }}</span>
      </div>
      <button class="btn" @click="$emit('refresh')">
        <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
          <path d="M21 12a9 9 0 1 1-3-6.7L21 8" stroke-linecap="round" />
          <path d="M21 3v5h-5" stroke-linecap="round" />
        </svg>
        刷新
      </button>
      <button class="btn primary" @click="$emit('open-tools')">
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
import { useSessionStore } from '../stores/session';
import { useFleetStore } from '../stores/fleet';
import { useMissionStore } from '../stores/mission';

defineEmits<{ 'toggle-sidebar': []; 'open-tools': []; refresh: [] }>();

const session = useSessionStore();
const fleet = useFleetStore();
const mission = useMissionStore();

async function onModelChange(event: Event) {
  const id = (event.target as HTMLSelectElement).value;
  if (!id) return;
  await fleet.selectModel(id);
  await mission.persist();
}
</script>

<style scoped>
.topbar {
  height: 54px;
  flex: 0 0 54px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 0 14px 0 10px;
  background: var(--panel);
  border-bottom: 1px solid var(--line);
  gap: 12px;
}
.left {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}
.icon-btn {
  width: 30px;
  height: 30px;
  border-radius: 8px;
  border: 0;
  background: transparent;
  color: var(--text-2);
  display: grid;
  place-items: center;
  cursor: pointer;
}
.icon-btn:hover {
  background: var(--panel-soft);
}
.titles {
  min-width: 0;
}
.title {
  font-size: 13.5px;
  font-weight: 600;
  max-width: 320px;
}
.sub {
  display: flex;
  align-items: center;
  gap: 5px;
  font-size: 10.5px;
  color: var(--muted);
  margin-top: 1px;
}
.sep {
  opacity: 0.5;
}
.right {
  display: flex;
  align-items: center;
  gap: 10px;
}
.model-pick {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 11px;
  color: var(--muted);
}
.model-pick .select {
  width: 208px;
  height: 28px;
  font-size: 11.5px;
}
.health {
  display: flex;
  align-items: center;
  gap: 4px;
  font-size: 10.5px;
  color: var(--muted);
  padding-right: 4px;
}
.health .dot {
  margin-left: 4px;
}
</style>
