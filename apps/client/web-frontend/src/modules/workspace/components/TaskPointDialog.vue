<template>
  <!--
    任务点补充弹框：自然语言里没识别到位置 / 高度时弹出。
    高度**默认留空**：留空 = 由后端按「楼顶 + 10 m / 空地 10 m」判定，填了才是指定高度。
    正在地图选点（clarify.pickingKey 有值）时整块让位，把地图完全交给用户点。
  -->
  <div v-if="clarify.open && !clarify.pickingKey" class="overlay">
    <div class="dialog">
      <div class="dialog-head">
        <div>
          <div class="dialog-title">补充任务点</div>
          <div class="dialog-sub">{{ clarify.reason || '确认位置后再执行；高度留空则按楼顶/空地自动定' }}</div>
        </div>
        <button class="icon-btn" title="关闭" @click="mission.clarifyCancel()">×</button>
      </div>

      <div class="dialog-body">
        <div class="bulk">
          <span class="bulk-label">统一高度</span>
          <input
            v-model.number="bulkAlt"
            class="input mono bulk-input"
            type="number"
            :min="ALT_MIN"
            :max="ALT_MAX"
            step="5"
            placeholder="留空自动"
          />
          <span class="unit">m</span>
          <button class="btn" @click="applyAll">应用到全部</button>
          <span class="bulk-hint">留空 = 楼顶 + 10 / 空地 10</span>
        </div>

        <div class="rows">
          <div v-for="(row, index) in clarify.rows" :key="row.key" class="row-card">
            <div class="row-head">
              <span class="no mono">{{ index + 1 }}</span>
              <input v-model="row.name" class="input name" placeholder="任务点名" />
              <span v-if="row.fromParse" class="tag ok">位置已识别</span>
              <span v-else-if="row.lon !== null && row.lat !== null" class="tag warn">已手选</span>
              <span v-else class="tag danger">位置待定</span>
              <button
                v-if="clarify.rows.length > 1"
                class="icon-btn"
                title="删除这个任务点"
                @click="mission.clarifyRemoveRow(row.key)"
              >
                −
              </button>
            </div>

            <div class="row-grid">
              <div class="field">
                <label>经度</label>
                <input
                  class="input mono"
                  type="number"
                  step="0.00001"
                  :value="row.lon ?? ''"
                  @input="setCoord(row, 'lon', $event)"
                />
              </div>
              <div class="field">
                <label>纬度</label>
                <input
                  class="input mono"
                  type="number"
                  step="0.00001"
                  :value="row.lat ?? ''"
                  @input="setCoord(row, 'lat', $event)"
                />
              </div>
              <div class="field">
                <label>高度 (m)<span v-if="row.alt === null && row.autoAlt !== null" class="auto-tag">自动</span></label>
                <input
                  class="input mono"
                  :class="{ auto: row.alt === null && row.autoAlt !== null }"
                  type="number"
                  :min="ALT_MIN"
                  :max="ALT_MAX"
                  step="1"
                  :value="row.alt ?? row.autoAlt ?? ''"
                  placeholder="自动"
                  @input="setAlt(row, $event)"
                />
              </div>
              <button class="btn pick" :class="{ on: row.lon !== null && row.lat !== null }" @click="mission.clarifyPick(row.key)">
                {{ row.lon === null || row.lat === null ? '地图选点' : '重选位置' }}
              </button>
            </div>

            <div v-if="row.suggestions.length" class="hint">
              地名库里有：{{ row.suggestions.join('、') }} —— 不对就点「地图选点」自己定
            </div>
            <div v-else-if="row.lon === null || row.lat === null" class="hint danger-text">
              没识别到这个点的位置：点「地图选点」在地图上点一下，或直接填经纬度
            </div>
          </div>
        </div>

        <button class="add" @click="mission.clarifyAddRow()">+ 再加一个任务点</button>

        <div v-if="clarify.error" class="error">{{ clarify.error }}</div>
      </div>

      <div class="dialog-foot">
        <span class="foot-hint">{{ complete ? '确认后按这些点继续规划 / 分配' : '还有任务点没定位置' }}</span>
        <span class="spacer"></span>
        <button class="btn" @click="mission.clarifyCancel()">取消</button>
        <button class="btn primary" :disabled="clarify.submitting || !complete" @click="mission.clarifyConfirm()">
          {{ clarify.submitting ? '执行中…' : '确认并执行' }}
        </button>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import { useMissionStore, type ClarifyRow } from '../stores/mission';

const ALT_MIN = 10;
const ALT_MAX = 120;

const mission = useMissionStore();
const clarify = mission.clarify;

/** 统一高度框：null = 留空（自动），不预填 100 这类默认值 */
const bulkAlt = ref<number | null>(null);

watch(
  () => clarify.open,
  (open) => {
    if (open) bulkAlt.value = clarify.rows[0]?.alt ?? null;
  },
);

/** 位置齐全才能提交（高度可留空，留空交给后端判定） */
const complete = computed(() =>
  clarify.rows.length > 0 &&
  clarify.rows.every((row) => row.lon !== null && row.lat !== null),
);

function clampAlt(value: number): number {
  return Math.max(ALT_MIN, Math.min(ALT_MAX, Math.round(value)));
}

/** 空值 = 留空（自动）；非空则夹进飞行带 */
function applyAll() {
  const raw = bulkAlt.value;
  const alt = raw === null || !Number.isFinite(Number(raw)) ? null : clampAlt(Number(raw));
  for (const row of clarify.rows) row.alt = alt;
  bulkAlt.value = alt;
}

function numOrNull(event: Event): number | null {
  const raw = (event.target as HTMLInputElement).value.trim();
  if (raw === '') return null;
  const value = Number(raw);
  return Number.isFinite(value) ? value : null;
}

function setCoord(row: ClarifyRow, key: 'lon' | 'lat', event: Event) {
  row[key] = numOrNull(event);
  // 用户手改过坐标，就不再算「解析识别出来的位置」
  row.fromParse = false;
  // 位置变了，自动高度（楼顶+10 / 空地 10）跟着重算
  if (row.lon !== null && row.lat !== null) void mission.refreshAutoAlt();
}

function setAlt(row: ClarifyRow, event: Event) {
  // 清空输入 = 留空 = 自动判定
  row.alt = numOrNull(event);
}
</script>

<style scoped>
.overlay {
  position: fixed;
  inset: 0;
  z-index: 45;
  background: rgba(15, 23, 42, 0.14);
  /* 靠左停靠：任务点都画在地图上，弹框居中会把它们全挡掉 */
  display: flex;
  align-items: center;
  justify-content: flex-start;
  padding: 24px 24px 24px 292px;
  backdrop-filter: blur(1px);
}
.dialog {
  width: 520px;
  max-width: calc(100vw - 340px);
  max-height: calc(100vh - 80px);
  display: flex;
  flex-direction: column;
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
  flex: 0 0 auto;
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
  overflow-y: auto;
}
.bulk {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 8px 10px;
  border-radius: 10px;
  background: var(--panel-soft);
  border: 1px solid var(--line);
  flex-wrap: wrap;
}
.bulk-label {
  font-size: 11px;
  color: var(--text-2);
}
.bulk-input {
  width: 86px;
  height: 28px;
}
.unit {
  font-size: 11px;
  color: var(--muted);
  margin-left: -4px;
}
.bulk-hint {
  font-size: 10px;
  color: var(--muted);
  margin-left: auto;
}
.rows {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.row-card {
  border: 1px solid var(--line);
  border-radius: 10px;
  padding: 9px 10px;
  display: flex;
  flex-direction: column;
  gap: 8px;
  background: #fff;
}
.row-head {
  display: flex;
  align-items: center;
  gap: 8px;
}
.no {
  width: 20px;
  height: 20px;
  border-radius: 6px;
  background: var(--brand-soft);
  color: var(--brand);
  font-size: 11px;
  display: grid;
  place-items: center;
  flex: 0 0 auto;
}
.name {
  flex: 1;
  min-width: 0;
  height: 28px;
}
.row-grid {
  display: grid;
  grid-template-columns: 1fr 1fr 84px 88px;
  gap: 8px;
  align-items: end;
}
.row-grid .input {
  height: 28px;
}
.row-grid .field > label {
  font-size: 10px;
}
.auto-tag {
  margin-left: 4px;
  padding: 0 4px;
  border-radius: 4px;
  background: var(--brand-soft);
  color: var(--brand);
  font-size: 9px;
}
.input.auto {
  color: var(--muted);
}
.pick {
  height: 28px;
  padding: 0 8px;
  font-size: 11px;
}
.pick.on {
  border-color: rgba(37, 99, 235, 0.45);
  color: var(--brand);
  background: var(--brand-soft);
}
.hint {
  font-size: 10.5px;
  color: var(--muted);
  line-height: 1.5;
}
.hint.danger-text {
  color: #b45309;
}
.add {
  align-self: flex-start;
  border: 1px dashed var(--line-strong);
  background: transparent;
  color: var(--text-2);
  border-radius: 8px;
  padding: 5px 10px;
  font-size: 11px;
  cursor: pointer;
}
.add:hover {
  border-color: rgba(37, 99, 235, 0.45);
  color: var(--brand);
}
.error {
  font-size: 11px;
  color: var(--danger);
  background: #fef2f2;
  border: 1px solid #fecaca;
  border-radius: 8px;
  padding: 6px 8px;
}
.dialog-foot {
  padding: 10px 16px 14px;
  display: flex;
  align-items: center;
  gap: 8px;
  border-top: 1px solid var(--line);
}
.foot-hint {
  font-size: 10.5px;
  color: var(--muted);
}
.spacer {
  flex: 1;
}
</style>
