<template>
  <!--
    任务点补充弹框：自然语言里没识别到位置 / 高度时弹出。
    高度**默认留空**：留空 = 由后端按「楼顶 + 10 m / 空地 10 m」判定，填了才是指定高度。
    正在地图选点（clarify.pickingKey 有值）时整块让位，把地图完全交给用户点。

    弹框靠右停靠在对话面板上：它要用户「确认位置」，却盖住地图时最致命——
    远端点场景几个点散在几十公里外，得先关掉弹框才看得到点在哪。
    遮罩不拦截指针事件，弹框开着也能拖动/缩放地图。
  -->
  <div v-if="clarify.open && !clarify.pickingKey" class="overlay">
    <div class="dialog" :class="{ collapsed }">
      <div class="dialog-head">
        <div>
          <div class="dialog-title">补充任务点</div>
          <div v-if="!collapsed" class="dialog-sub">{{ clarify.reason || '确认位置后再执行；高度留空则按楼顶/空地自动定' }}</div>
        </div>
        <button
          class="icon-btn"
          :title="collapsed ? '展开' : '收起，先看地图'"
          @click="collapsed = !collapsed"
        >
          {{ collapsed ? '▢' : '–' }}
        </button>
        <button class="icon-btn" title="关闭" @click="mission.clarifyCancel()">×</button>
      </div>

      <template v-if="!collapsed">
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
              <div class="field">
                <label>
                  载荷 (kg)
                  <span v-if="row.payload !== null" class="auto-tag parsed" title="从你的话里识别出来的，可改">已识别</span>
                </label>
                <input
                  class="input mono"
                  type="number"
                  min="0"
                  max="1000"
                  step="0.5"
                  :value="row.payload ?? ''"
                  placeholder="未指定"
                  @input="setPayload(row, $event)"
                />
              </div>
            </div>

            <div class="row-actions">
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
      </template>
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

/** 收起成一条窄栏：用户要先看清地图上几个点的分布时用 */
const collapsed = ref(false);

watch(
  () => clarify.open,
  (open) => {
    if (open) {
      bulkAlt.value = clarify.rows[0]?.alt ?? null;
      collapsed.value = false;
    }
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

function setPayload(row: ClarifyRow, event: Event) {
  // 清空 = 没指定载荷（落库按 0）；负数一律当没填
  const value = numOrNull(event);
  row.payload = value !== null && value > 0 ? value : null;
}
</script>

<style scoped>
/* 靠右停靠在对话面板上：弹框要用户「确认位置」，盖住地图时最要命——
   远端点散布在几十公里外，必须先关掉弹框才看得到点在哪。
   遮罩不拦截指针事件，弹框开着照样能拖动 / 缩放地图。 */
.overlay {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  padding: 24px;
  background: transparent;
  backdrop-filter: none;
  pointer-events: none;
}
.dialog {
  width: calc(var(--right-w) - 16px);
  min-width: 320px;
  max-width: calc(100vw - 48px);
  pointer-events: auto;
}
.dialog.collapsed {
  width: auto;
  min-width: 0;
}
.dialog.collapsed .dialog-head {
  align-items: center;
  border-bottom: 0;
  padding: 10px 12px;
}
.bulk {
  display: flex;
  align-items: center;
  gap: var(--sp-2);
  padding: 8px 10px;
  border-radius: var(--r-lg);
  background: var(--panel-soft);
  border: 1px solid var(--line);
  flex-wrap: wrap;
}
.bulk-label {
  font-size: var(--fs-xs);
  color: var(--text-2);
}
.bulk-input {
  width: 86px;
}
.unit {
  font-size: var(--fs-xs);
  color: var(--muted);
  margin-left: -4px;
}
.bulk-hint {
  font-size: var(--fs-xs);
  color: var(--muted);
  margin-left: auto;
}
.rows {
  display: flex;
  flex-direction: column;
  gap: var(--sp-2);
}
.row-card {
  border: 1px solid var(--line);
  border-radius: var(--r-lg);
  padding: 10px;
  display: flex;
  flex-direction: column;
  gap: var(--sp-2);
  background: var(--panel);
}
.row-head {
  display: flex;
  align-items: center;
  gap: var(--sp-2);
}
.no {
  width: 22px;
  height: 22px;
  border-radius: var(--r-sm);
  background: var(--brand-soft);
  color: var(--brand);
  font-size: var(--fs-xs);
  display: grid;
  place-items: center;
  flex: 0 0 auto;
}
.name {
  flex: 1;
  min-width: 0;
}
/* 弹框变窄（停在对话面板上）后四列挤不下：经纬度一行、高度+载荷一行 */
.row-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: var(--sp-2);
  align-items: end;
}
.row-grid .input {
  height: 28px;
}
.row-actions {
  display: flex;
  justify-content: flex-end;
  margin-top: var(--sp-2);
}
.auto-tag {
  margin-left: 4px;
  padding: 0 4px;
  border-radius: 4px;
  background: var(--brand-soft);
  color: var(--brand);
  font-size: var(--fs-xs);
}
.auto-tag.parsed {
  background: var(--ok-soft, var(--brand-soft));
  color: var(--ok-text, var(--brand));
}
.input.auto {
  color: var(--muted);
}
.pick {
  height: 28px;
  padding: 0 8px;
  font-size: var(--fs-xs);
}
.pick.on {
  border-color: var(--brand-line);
  color: var(--brand);
  background: var(--brand-soft);
}
.hint.danger-text {
  color: var(--warn-text);
}
.add {
  align-self: flex-start;
  border: 1px dashed var(--line-strong);
  background: transparent;
  color: var(--text-2);
  border-radius: var(--r-md);
  padding: 6px 10px;
  font-size: var(--fs-xs);
  cursor: pointer;
}
.add:hover {
  border-color: var(--brand-line);
  color: var(--brand);
}
.foot-hint {
  font-size: var(--fs-xs);
  color: var(--muted);
}
</style>
