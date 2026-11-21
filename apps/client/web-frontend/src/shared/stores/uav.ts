// Pinia Store — 无人机状态管理（统一走 Python 资源模块）

import { defineStore } from 'pinia';
import { ref } from 'vue';
import type { Uav } from '@/api/types';
import { pythonApi } from '@/api';

export const useUavStore = defineStore('uav', () => {
  const uavs = ref<Uav[]>([]);
  const loading = ref(false);

  async function fetchUavs() {
    loading.value = true;
    try {
      const data = await pythonApi.listUavs();
      uavs.value = data.uavs;
    } finally {
      loading.value = false;
    }
  }

  async function createUav(data: Parameters<typeof pythonApi.createUav>[0]) {
    const uav = await pythonApi.createUav(data);
    uavs.value.push(uav);
    return uav;
  }

  return { uavs, loading, fetchUavs, createUav };
});
