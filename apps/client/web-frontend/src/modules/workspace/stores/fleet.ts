// 机队 + 空域模型 store

import { defineStore } from 'pinia';
import { computed, ref } from 'vue';
import type { AirspaceModel, AirspaceModelDetail, Uav } from '@/api/types';
import { nodeApi, errorText } from '@/api/node';
import { pythonApi } from '@/api/python';
import { lonLatToLocal } from '../lib/geo';

export interface UavDraft {
  airframe_model: string;
  sensors: NonNullable<Uav['sensors']>;
  id: string;
  lon: number;
  lat: number;
  z: number;
  speed: number;
  max_payload: number;
  battery: number;
  status: string;
}

export const useFleetStore = defineStore('workspace-fleet', () => {
  const models = ref<AirspaceModel[]>([]);
  const modelId = ref('lhasa_osm_v2');
  const model = ref<AirspaceModelDetail | null>(null);
  const uavs = ref<Uav[]>([]);
  const selectedUavId = ref('');
  const loading = ref(false);
  const error = ref('');
  const nodeOnline = ref(false);
  const pythonOnline = ref(false);

  const selectedUav = computed(() => uavs.value.find((u) => u.id === selectedUavId.value) ?? null);
  const frame = computed(() => model.value?.frame ?? null);
  const activeCount = computed(() => uavs.value.filter((u) => u.status === 'in_flight').length);
  const readyCount = computed(() => uavs.value.filter((u) => u.status === 'idle').length);
  const avgBattery = computed(() => {
    if (uavs.value.length === 0) return 0;
    return uavs.value.reduce((sum, u) => sum + u.battery, 0) / uavs.value.length;
  });

  async function checkHealth() {
    const [node, py] = await Promise.allSettled([nodeApi.health(), pythonApi.health()]);
    nodeOnline.value = node.status === 'fulfilled';
    pythonOnline.value = py.status === 'fulfilled';
  }

  async function loadModels(preferred?: string) {
    models.value = await nodeApi.listAirspaceModels();
    const target = preferred && models.value.some((m) => m.id === preferred)
      ? preferred
      : models.value[0]?.id;
    if (target) await selectModel(target);
  }

  async function selectModel(id: string) {
    modelId.value = id;
    model.value = await nodeApi.getAirspaceModel(id);
  }

  async function loadUavs() {
    const data = await pythonApi.listUavs();
    uavs.value = data.uavs ?? [];
    if (!selectedUavId.value || !uavs.value.some((u) => u.id === selectedUavId.value)) {
      selectedUavId.value =
        uavs.value.find((u) => u.status === 'idle')?.id ?? uavs.value[0]?.id ?? '';
    }
  }

  async function boot(preferredModel?: string) {
    loading.value = true;
    error.value = '';
    try {
      // Node 的 dev 启动器要先编译再 listen（冷启动 10~20s），首屏这会儿打过去
      // 只会拿到代理的 500。所以多轮重试 + 递增间隔，等后端真正起来。
      const MAX_ATTEMPTS = 10;
      for (let attempt = 0; attempt < MAX_ATTEMPTS; attempt += 1) {
        await checkHealth();
        if (nodeOnline.value && !model.value) {
          try {
            await loadModels(preferredModel);
          } catch (err) {
            error.value = errorText(err);
          }
        }
        if (pythonOnline.value && uavs.value.length === 0) {
          try {
            await loadUavs();
          } catch (err) {
            error.value = errorText(err);
          }
        }
        if (model.value && uavs.value.length > 0) {
          error.value = '';
          break;
        }
        if (attempt < MAX_ATTEMPTS - 1) {
          await new Promise((r) => setTimeout(r, Math.min(1000 + attempt * 400, 3000)));
        }
      }

      // 重试到底还是没起来：给一句能照着做的提示，别把 axios 的原文丢给用户
      if (!model.value) {
        error.value =
          error.value ||
          `后端未就绪（已重试 ${MAX_ATTEMPTS} 次）：确认 3000 端口已启动，Node 首次编译需要十几秒`;
      }
    } finally {
      loading.value = false;
    }
  }

  async function addUav(draft: UavDraft) {
    const local = toLocal(draft);
    const created = await pythonApi.createUav({
      id: draft.id.trim(),
      position: { x: local.x, y: local.y, z: draft.z },
      speed: draft.speed,
      max_payload: draft.max_payload,
      airframe_model: draft.airframe_model.trim() || null,
      sensors: draft.sensors,
      battery: draft.battery,
    });
    await loadUavs();
    selectedUavId.value = created.id;
    return created;
  }

  /** 同一编号使用已有保存接口更新，保留所属基站。 */
  async function updateUav(originalId: string, draft: UavDraft) {
    const before = uavs.value.find((u) => u.id === originalId);
    const local = toLocal(draft);
    const needRebuild =
      !before ||
      (before.airframe_model ?? '') !== draft.airframe_model.trim() ||
      JSON.stringify(before.sensors ?? {}) !== JSON.stringify(draft.sensors) ||
      before.speed !== draft.speed ||
      before.max_payload !== draft.max_payload ||
      before.battery !== draft.battery ||
      before.position.x !== local.x ||
      before.position.y !== local.y ||
      before.position.z !== draft.z ||
      originalId !== draft.id;

    if (needRebuild) {
      if (before && originalId !== draft.id.trim()) await pythonApi.deleteUav(originalId);
      await pythonApi.createUav({
        id: draft.id.trim(),
        position: { x: local.x, y: local.y, z: draft.z },
        speed: draft.speed,
        max_payload: draft.max_payload,
        base_id: before?.base_id,
        airframe_model: draft.airframe_model.trim() || null,
        sensors: draft.sensors,
        battery: draft.battery,
      });
    }
    if (!before || needRebuild || before.status !== draft.status) {
      await pythonApi.updateUavStatus(draft.id.trim(), draft.status);
    }
    await loadUavs();
    selectedUavId.value = draft.id.trim();
  }

  async function setStatus(id: string, status: string) {
    await pythonApi.updateUavStatus(id, status);
    await loadUavs();
  }

  async function removeUav(id: string) {
    await pythonApi.deleteUav(id);
    await loadUavs();
  }

  function toLocal(draft: { lon: number; lat: number }) {
    const local = lonLatToLocal(draft.lon, draft.lat, frame.value);
    if (!local) throw new Error('空域模型未加载，无法换算坐标');
    return local;
  }

  return {
    models,
    modelId,
    model,
    uavs,
    selectedUavId,
    selectedUav,
    frame,
    loading,
    error,
    nodeOnline,
    pythonOnline,
    activeCount,
    readyCount,
    avgBattery,
    boot,
    loadModels,
    selectModel,
    loadUavs,
    loadUavsRaw: loadUavs,
    addUav,
    updateUav,
    setStatus,
    removeUav,
    checkHealth,
  };
});
