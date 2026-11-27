<template>
  <div class="app">
    <AppSidebar :open="sidebarOpen" @created="onSpaceChanged" @select="onSpaceChanged" />

    <div class="main">
      <AppTopBar
        @toggle-sidebar="sidebarOpen = !sidebarOpen"
        @open-tools="drawerOpen = true"
        @refresh="refreshAll"
      />

      <div class="body">
        <div class="map-wrap">
          <div v-if="!session.ready" class="map-loading">正在准备工程…</div>
          <MapView v-else />
          <div v-if="session.bootError" class="boot-error">{{ session.bootError }}</div>
        </div>

        <RightPanel
          @add-uav="openFleetDialog(null)"
          @edit-uav="openFleetDialog"
          @refresh-fleet="fleet.loadUavs()"
        />
      </div>
    </div>

    <ToolDrawer :open="drawerOpen" @close="drawerOpen = false" />
    <FleetDialog
      :open="fleetDialogOpen"
      :edit-id="editingUavId"
      @close="fleetDialogOpen = false"
      @saved="fleet.loadUavs()"
    />
    <TaskPointDialog />
  </div>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue';
import AppSidebar from '../components/AppSidebar.vue';
import AppTopBar from '../components/AppTopBar.vue';
import RightPanel from '../components/RightPanel.vue';
import ToolDrawer from '../components/ToolDrawer.vue';
import FleetDialog from '../components/FleetDialog.vue';
import TaskPointDialog from '../components/TaskPointDialog.vue';
import MapView from '../components/MapView.vue';
import { useSessionStore } from '../stores/session';
import { useFleetStore } from '../stores/fleet';
import { useMissionStore } from '../stores/mission';

const session = useSessionStore();
const fleet = useFleetStore();
const mission = useMissionStore();

const sidebarOpen = ref(true);
const drawerOpen = ref(false);
const fleetDialogOpen = ref(false);
const editingUavId = ref<string | null>(null);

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
.map-wrap {
  flex: 1;
  min-width: 0;
  position: relative;
  margin: 10px;
  border-radius: 14px;
  overflow: hidden;
  box-shadow: var(--shadow-sm);
  border: 1px solid var(--line);
  background: #eef2f7;
}
.map-loading {
  height: 100%;
  display: grid;
  place-items: center;
  font-size: 12px;
  color: var(--muted);
}
.boot-error {
  position: absolute;
  left: 50%;
  top: 50%;
  transform: translate(-50%, -50%);
  background: #fff;
  border: 1px solid #fecaca;
  color: #b91c1c;
  padding: 10px 14px;
  border-radius: 10px;
  font-size: 12px;
  max-width: 380px;
  line-height: 1.6;
}
</style>
