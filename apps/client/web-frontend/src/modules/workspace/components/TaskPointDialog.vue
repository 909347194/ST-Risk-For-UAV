<template>
  <!--
    任务点补充弹框：只在**位置**没识别到时弹出。
    飞行高度用句子里的高度或当前巡航高度，终点高度由后端按建筑关系判定，
    这里不再让用户逐个/统一填高度。
    正在地图选点（clarify.pickingKey 有值）时整块让位，把地图完全交给用户点。
  -->
  <div v-if="clarify.open && !clarify.pickingKey" class="overlay">
    <div class="dialog">
      <div class="dialog-head">
        <div>
          <div class="dialog-title">补充任务点</div>
          <div class="dialog-sub">{{ clarify.reason || '确认每个任务点的位置后再执行（飞行高度按当前巡航高度，终点高度按楼顶/空地自动定）' }}</div>
        </div>
        <button class="icon-btn" title="关闭" @click="mission.clarifyCancel()">×</button>
      </div>

      <div class="dialog-body">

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
import { computed } from 'vue';
import { useMissionStore, type ClarifyRow } from '../stores/mission';

const mission = useMissionStore();
const clarify = mission.clarify;

/** 位置齐全才能提交（高度不再在这里定） */
const complete = computed(() =>
  clarify.rows.length > 0 &&
  clarify.rows.every((row) => row.lon !== null && row.lat !== null),
);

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
  grid-template-columns: 1fr 1fr 88px;
  gap: 8px;
  align-items: end;
}
.row-grid .input {
  height: 28px;
}
.row-grid .field > label {
  font-size: 10px;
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
