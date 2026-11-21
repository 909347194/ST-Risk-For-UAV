<template>
  <div v-if="open" class="overlay" @click.self="$emit('close')">
    <div class="dialog">
      <div class="dialog-head">
        <div>
          <div class="dialog-title">{{ editId ? '更改无人机' : '加入无人机' }}</div>
          <div class="dialog-sub">
            {{ editId ? '除状态外的字段会重建该机（同一 id）' : '坐标按空域模型原点换算成局部米制入库' }}
          </div>
        </div>
        <button class="icon-btn" @click="$emit('close')">×</button>
      </div>

      <div class="dialog-body">
        <div class="field">
          <label>编号</label>
          <input v-model="form.id" class="input" placeholder="uav-lh-11" />
        </div>
        <div class="grid-2">
          <div class="field">
            <label>经度</label>
            <input v-model.number="form.lon" class="input mono" type="number" step="0.00001" />
          </div>
          <div class="field">
            <label>纬度</label>
            <input v-model.number="form.lat" class="input mono" type="number" step="0.00001" />
          </div>
        </div>
        <div class="grid-2">
          <div class="field">
            <label>高度 (m)</label>
            <input v-model.number="form.z" class="input" type="number" step="1" />
          </div>
          <div class="field">
            <label>状态</label>
            <select v-model="form.status" class="select">
              <option v-for="(text, key) in STATUS_TEXT" :key="key" :value="key">{{ text }}</option>
            </select>
          </div>
        </div>
        <div class="grid-2">
          <div class="field">
            <label>最大速度 (m/s)</label>
            <input v-model.number="form.speed" class="input" type="number" step="1" />
          </div>
          <div class="field">
            <label>最大载荷 (kg)</label>
            <input v-model.number="form.max_payload" class="input" type="number" step="0.5" />
          </div>
        </div>
        <div class="field">
          <label>电池容量 (Wh)</label>
          <input v-model.number="form.battery" class="input" type="number" step="10" />
        </div>

        <div v-if="error" class="error">{{ error }}</div>
      </div>

      <div class="dialog-foot">
        <button v-if="editId" class="btn danger" :disabled="saving" @click="remove">移除</button>
        <span class="spacer"></span>
        <button class="btn" @click="$emit('close')">取消</button>
        <button class="btn primary" :disabled="saving" @click="save">{{ saving ? '保存中…' : '保存' }}</button>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { reactive, ref, watch } from 'vue';
import type { UavDraft } from '../stores/fleet';
import { useFleetStore } from '../stores/fleet';
import { useSessionStore } from '../stores/session';
import { localToLonLat } from '../lib/geo';
import { STATUS_TEXT } from '../lib/format';

const props = defineProps<{ open: boolean; editId: string | null }>();
const emit = defineEmits<{ close: []; saved: [] }>();

const fleet = useFleetStore();
const session = useSessionStore();

const form = reactive<UavDraft>({
  id: '',
  lon: 91.128,
  lat: 29.652,
  z: 0,
  speed: 12,
  max_payload: 2.5,
  battery: 480,
  status: 'idle',
});
const error = ref('');
const saving = ref(false);

watch(
  () => [props.open, props.editId] as const,
  ([open, editId]) => {
    if (!open) return;
    error.value = '';
    if (editId) {
      const uav = fleet.uavs.find((u) => u.id === editId);
      if (!uav) return;
      const pos = localToLonLat(uav.position.x, uav.position.y, fleet.frame);
      form.id = uav.id;
      form.lon = pos?.lon ?? 91.128;
      form.lat = pos?.lat ?? 29.652;
      form.z = uav.position.z ?? 0;
      form.speed = uav.speed;
      form.max_payload = uav.max_payload;
      form.battery = uav.battery;
      form.status = uav.status;
    } else {
      form.id = '';
      form.lon = fleet.model?.frame.originLon ?? 91.13;
      form.lat = fleet.model?.frame.originLat ?? 29.65;
      form.z = 0;
      form.speed = 12;
      form.max_payload = 2.5;
      form.battery = 480;
      form.status = 'idle';
    }
  },
  { immediate: true },
);

async function save() {
  if (!form.id.trim()) {
    error.value = '编号不能为空';
    return;
  }
  saving.value = true;
  error.value = '';
  try {
    if (props.editId) {
      await fleet.updateUav(props.editId, { ...form });
      await session.log({ action: '更改无人机', status: 'ok', detail: `${props.editId} → ${form.id}` });
    } else {
      await fleet.addUav({ ...form });
      await session.log({ action: '加入无人机', status: 'ok', detail: form.id });
    }
    emit('saved');
    emit('close');
  } catch (err) {
    error.value = err instanceof Error ? err.message : '保存失败';
    await session.log({ action: props.editId ? '更改无人机' : '加入无人机', status: 'fail', detail: error.value });
  } finally {
    saving.value = false;
  }
}

async function remove() {
  if (!props.editId) return;
  if (!window.confirm(`确认移除 ${props.editId}？`)) return;
  saving.value = true;
  try {
    await fleet.removeUav(props.editId);
    await session.log({ action: '移除无人机', status: 'ok', detail: props.editId });
    emit('saved');
    emit('close');
  } catch (err) {
    error.value = err instanceof Error ? err.message : '移除失败';
  } finally {
    saving.value = false;
  }
}
</script>

<style scoped>
.overlay {
  position: fixed;
  inset: 0;
  z-index: 40;
  background: rgba(15, 23, 42, 0.28);
  display: grid;
  place-items: center;
  backdrop-filter: blur(2px);
}
.dialog {
  width: 380px;
  background: #fff;
  border-radius: 14px;
  box-shadow: var(--shadow-md);
  overflow: hidden;
}
.dialog-head {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  padding: 14px 16px 10px;
  border-bottom: 1px solid var(--line);
}
.dialog-title {
  font-size: 13.5px;
  font-weight: 600;
}
.dialog-sub {
  font-size: 10.5px;
  color: var(--muted);
  margin-top: 3px;
}
.icon-btn {
  border: 0;
  background: transparent;
  font-size: 18px;
  line-height: 1;
  color: var(--muted);
  cursor: pointer;
  width: 24px;
  height: 24px;
  border-radius: 6px;
}
.icon-btn:hover {
  background: var(--panel-soft);
  color: var(--text);
}
.dialog-body {
  padding: 12px 16px;
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.dialog-foot {
  padding: 10px 16px 14px;
  display: flex;
  align-items: center;
  gap: 8px;
}
.spacer {
  flex: 1;
}
.error {
  font-size: 11px;
  color: var(--danger);
  background: #fef2f2;
  border: 1px solid #fecaca;
  border-radius: 8px;
  padding: 6px 8px;
}
</style>
