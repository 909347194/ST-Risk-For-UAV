<template>
  <div class="app">
    <AppSidebar
      :open="sidebarOpen"
      @toggle="toggleSidebar"
      @created="onSpaceChanged"
      @select="onSpaceChanged"
    />

    <div class="main">
      <AppTopBar
        :compact="viewport.compact.value"
        :panel-open="ui.panelOpen"
        :tools-open="drawerOpen"
        @toggle-sidebar="toggleSidebar"
        @toggle-panel="ui.panelOpen = !ui.panelOpen"
        @open-tools="drawerOpen = !drawerOpen"
        @refresh="refreshAll"
      />

      <div class="body">
        <div class="stage">
          <!-- 后端没起来时必须看得见：以前这段文案只存在 store 里，界面只有一个红点 -->
          <div v-if="fleet.error" class="banner danger stage-banner">
            <span class="banner-text">{{ fleet.error }}</span>
            <button class="btn sm" :disabled="fleet.loading" @click="refreshAll">重试</button>
          </div>

          <div class="map-wrap">
            <div v-if="!session.ready" class="map-loading">
              <div class="skeleton map-skeleton"></div>
              <div class="map-loading-text">正在准备工程…</div>
            </div>
            <MapView v-else />
            <div v-if="session.bootError" class="boot-error">{{ session.bootError }}</div>
          </div>
        </div>

        <ToolDrawer
          :open="drawerOpen"
          :floating="viewport.compact.value"
          @close="drawerOpen = false"
        />

        <RightPanel
          :floating="viewport.compact.value"
          :open="ui.panelOpen"
          @close="ui.panelOpen = false"
          @add-uav="openFleetDialog(null)"
          @edit-uav="openFleetDialog"
          @refresh-fleet="fleet.loadUavs()"
        />
      </div>
    </div>

    <FleetDialog
      :open="fleetDialogOpen"
      :edit-id="editingUavId"
      @close="fleetDialogOpen = false"
      @saved="fleet.loadUavs()"
    />
    <TaskPointDialog />
    <ToastHost />
  </div>
</template>

<script setup lang="ts">
import { onMounted, ref, watch } from 'vue';
import AppSidebar from '../components/AppSidebar.vue';
import AppTopBar from '../components/AppTopBar.vue';
import RightPanel from '../components/RightPanel.vue';
import ToolDrawer from '../components/ToolDrawer.vue';
import FleetDialog from '../components/FleetDialog.vue';
import TaskPointDialog from '../components/TaskPointDialog.vue';
import MapView from '../components/MapView.vue';
import ToastHost from '../components/ToastHost.vue';
import { useSessionStore } from '../stores/session';
import { useFleetStore } from '../stores/fleet';
import { useMissionStore } from '../stores/mission';
import { useUiStore } from '../stores/ui';
import { useViewport } from '../composables/useViewport';

const session = useSessionStore();
const fleet = useFleetStore();
const mission = useMissionStore();
const ui = useUiStore();
const viewport = useViewport();

const sidebarOpen = ref(true);
/** 用户手动折叠过侧栏后，就不再被断点自动接管 */
const sidebarTouched = ref(false);
const drawerOpen = ref(false);
const fleetDialogOpen = ref(false);
const editingUavId = ref<string | null>(null);

function toggleSidebar() {
  sidebarTouched.value = true;
  sidebarOpen.value = !sidebarOpen.value;
}

// 窄屏默认把侧栏收成图标条；窄到一定程度右栏改浮层并默认收起
watch(
  () => viewport.narrow.value,
  (narrow) => {
    if (!sidebarTouched.value) sidebarOpen.value = !narrow;
  },
  { immediate: true },
);
watch(
  () => viewport.compact.value,
  (compact) => {
    ui.panelOpen = !compact;
  },
  { immediate: true },
);

// 每次操作结果弹一条 toast（lastAction 之前只在右栏小卡片里，容易被忽略）
watch(
  () => mission.lastAction?.ts,
  () => {
    const action = mission.lastAction;
    if (!action) return;
    ui.push(action.status === 'ok' ? 'ok' : 'danger', action.title, action.detail);
  },
);

onMounted(async () => {
  await session.boot();
  // 先把任务/航线恢复出来：fleet.boot() 要等接口，若放在它后面，
  // 用户在这几秒内点选的任务会被旧状态覆盖回去。
  mission.restore(session.loadedState);
  const savedModel = (session.loadedState?.modelId as string | undefined) ?? undefined;
  await fleet.boot(savedModel);
});

function onSpaceChanged() {
  mission.restore(session.loadedState);
  const modelId = session.loadedState?.modelId as string | undefined;
  if (modelId && fleet.models.some((m) => m.id === modelId)) {
    void fleet.selectModel(modelId);
  }
}

function openFleetDialog(id: string | null) {
  editingUavId.value = id;
  fleetDialogOpen.value = true;
}

async function refreshAll() {
  await fleet.boot(fleet.modelId);
  await session.refresh();
}
</script>

<style scoped>
.app {
  height: 100vh;
  display: flex;
  overflow: hidden;
  background: var(--bg);
}
.main {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
}
.body {
  flex: 1;
  min-height: 0;
  display: flex;
}
.stage {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  padding: 10px;
  gap: var(--sp-2);
}
.stage-banner {
  flex: 0 0 auto;
}
.map-wrap {
  flex: 1;
  min-height: 0;
  position: relative;
  border-radius: var(--r-xl);
  overflow: hidden;
  box-shadow: var(--shadow-sm);
  border: 1px solid var(--line);
  background: var(--map-bg);
}
.map-loading {
  position: absolute;
  inset: 0;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: var(--sp-3);
}
.map-skeleton {
  width: min(320px, 60%);
  height: 10px;
}
.map-loading-text {
  font-size: var(--fs-sm);
  color: var(--muted);
}
.boot-error {
  position: absolute;
  left: 50%;
  top: 50%;
  transform: translate(-50%, -50%);
  background: var(--panel);
  border: 1px solid var(--danger-line);
  color: var(--danger-text);
  padding: 10px 14px;
  border-radius: var(--r-lg);
  font-size: var(--fs-sm);
  max-width: 380px;
  line-height: 1.6;
  box-shadow: var(--shadow-md);
}
</style>
