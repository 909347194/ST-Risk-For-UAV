<template>
  <div class="toast-host" role="status" aria-live="polite">
    <div v-for="toast in ui.toasts" :key="toast.id" class="toast" :class="toast.tone">
      <span class="dot" :class="toast.tone === 'ok' ? 'ok' : toast.tone"></span>
      <div class="toast-body">
        <div class="toast-title">{{ toast.title }}</div>
        <div v-if="toast.detail" class="toast-detail">{{ toast.detail }}</div>
      </div>
      <button class="icon-btn sm" title="关闭" aria-label="关闭通知" @click="ui.dismiss(toast.id)">×</button>
    </div>
  </div>
</template>

<script setup lang="ts">
import { useUiStore } from '../stores/ui';

const ui = useUiStore();
</script>

<style scoped>
.toast-host {
  position: fixed;
  top: calc(var(--topbar-h) + 12px);
  left: 50%;
  transform: translateX(-50%);
  z-index: 60;
  display: flex;
  flex-direction: column;
  gap: var(--sp-2);
  width: min(380px, calc(100vw - 32px));
  pointer-events: none;
}
.toast {
  pointer-events: auto;
  display: flex;
  align-items: flex-start;
  gap: var(--sp-2);
  padding: 9px 8px 9px 12px;
  border-radius: var(--r-lg);
  background: var(--panel);
  border: 1px solid var(--line);
  box-shadow: var(--shadow-md);
  animation: toast-in 0.2s var(--ease);
}
.toast .dot {
  margin-top: 6px;
}
.toast.danger {
  border-color: var(--danger-line);
}
.toast.warn {
  border-color: var(--warn-line);
}
.toast-body {
  flex: 1;
  min-width: 0;
}
.toast-title {
  font-size: var(--fs-sm);
  font-weight: 600;
}
.toast-detail {
  margin-top: 2px;
  font-size: var(--fs-xs);
  color: var(--text-2);
  line-height: 1.5;
  word-break: break-word;
}
@keyframes toast-in {
  from {
    opacity: 0;
    transform: translateY(-6px);
  }
  to {
    opacity: 1;
    transform: translateY(0);
  }
}
</style>
