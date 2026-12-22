<template>
  <div class="grid-2 sensor-fields">
    <label v-for="field in fields" :key="field.key" class="field">
      <span>{{ field.label }}</span>
      <input class="input" type="number" min="0" :max="field.max" :step="field.step"
        placeholder="0" :value="ratings[field.key]"
        @input="change(field.key, $event)" />
    </label>
  </div>
  <label class="rtk"><input type="checkbox" :checked="ratings.rtk"
    @change="ratings = { ...ratings, rtk: !ratings.rtk }" />{{ requirement ? '必须支持 RTK' : '支持 RTK' }}</label>
</template>

<script setup lang="ts">
import type { SensorRatings } from '@/api/types';
defineProps<{ requirement?: boolean }>();
const ratings = defineModel<SensorRatings>({ required: true });
const fields = [
  { key: 'rgb_mp', label: '可见光 (MP)', step: 0.1, max: 10000 },
  { key: 'thermal_width_px', label: '热成像宽度 (px)', step: 1, max: 100000 },
  { key: 'lidar_points_per_s', label: '激光雷达 (点/秒)', step: 1, max: 1e10 },
  { key: 'multispectral_bands', label: '多光谱波段数', step: 1, max: 10000 },
] as const;
function change(key: typeof fields[number]['key'], event: Event) {
  const input = event.target as HTMLInputElement;
  ratings.value = { ...ratings.value, [key]: input.value === '' ? 0 : input.valueAsNumber };
}
</script>

<style scoped>
.sensor-fields { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px; }
.field { display: grid; gap: 5px; min-width: 0; font-size: var(--fs-xs); color: var(--muted); }
.rtk { display: flex; align-items: center; gap: 6px; margin: 8px 0; }
</style>
