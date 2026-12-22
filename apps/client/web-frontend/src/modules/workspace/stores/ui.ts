// 界面状态 store — toast 通知 + 右侧面板标签页
//
// 只管展示层：不碰任何业务状态，任务/航线/会话逻辑仍在各自 store 里。

import { defineStore } from 'pinia';
import { ref } from 'vue';

export type ToastTone = 'ok' | 'warn' | 'danger' | 'info';

export interface Toast {
  id: string;
  tone: ToastTone;
  title: string;
  detail?: string;
}

export type PanelTab = 'chat' | 'dispatch' | 'fleet';

/** 工具抽屉的标签页：放 store 里，任务卡上的「风险评估」按钮才能直接跳过去 */
export type ToolTab = 'plan' | 'allocate' | 'adapt' | 'risk' | 'monitor';

export const useUiStore = defineStore('workspace-ui', () => {
  const toasts = ref<Toast[]>([]);
  /** 右侧面板当前标签页 */
  const panelTab = ref<PanelTab>('chat');
  /** 窄屏下右栏改成浮层，这里记它开没开 */
  const panelOpen = ref(true);
  /** 工具抽屉：默认关闭，标签页默认停在「规划」 */
  const toolsOpen = ref(false);
  const toolTab = ref<ToolTab>('plan');

  /** 从主流程直接跳到某个工具页（风险评估入口就是这么进的） */
  function openTool(tab: ToolTab) {
    toolTab.value = tab;
    toolsOpen.value = true;
  }

  let seq = 0;
  const timers = new Map<string, ReturnType<typeof setTimeout>>();

  function push(tone: ToastTone, title: string, detail?: string, ttl = 3600) {
    seq += 1;
    const id = `toast-${seq}`;
    toasts.value.push({ id, tone, title, detail });
    // 最多同时留 4 条，多的从最旧的开始丢
    while (toasts.value.length > 4) {
      const oldest = toasts.value.shift();
      if (oldest) {
        const timer = timers.get(oldest.id);
        if (timer) clearTimeout(timer);
        timers.delete(oldest.id);
      }
    }
    timers.set(
      id,
      setTimeout(() => dismiss(id), ttl),
    );
  }

  function dismiss(id: string) {
    const timer = timers.get(id);
    if (timer) clearTimeout(timer);
    timers.delete(id);
    toasts.value = toasts.value.filter((item) => item.id !== id);
  }

  return { toasts, panelTab, panelOpen, toolsOpen, toolTab, openTool, push, dismiss };
});
