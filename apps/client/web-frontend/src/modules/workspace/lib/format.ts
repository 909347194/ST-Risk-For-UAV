// 展示层格式化

export function fmtDistance(m: number | null | undefined): string {
  if (m === null || m === undefined || !Number.isFinite(m)) return '—';
  return m >= 1000 ? `${(m / 1000).toFixed(2)} km` : `${Math.round(m)} m`;
}

export function fmtDuration(s: number | null | undefined): string {
  if (s === null || s === undefined || !Number.isFinite(s)) return '—';
  if (s < 60) return `${Math.round(s)} s`;
  const min = Math.floor(s / 60);
  const sec = Math.round(s % 60);
  if (min < 60) return `${min} 分 ${String(sec).padStart(2, '0')} 秒`;
  const h = Math.floor(min / 60);
  return `${h} 时 ${min % 60} 分`;
}

/**
 * 航点平均间距。
 *
 * 规划库把每一段固定重采样到 60 个节点，航点数只反映"有几段"、不反映远近
 * （1.8 km 与 9.5 km 的单段都是 60 点），间距才看得出航线被离散得粗不粗。
 */
export function fmtSpacing(distance: number | null | undefined, waypoints: number | null | undefined): string {
  if (distance === null || distance === undefined || waypoints === null || waypoints === undefined) return '—';
  if (!Number.isFinite(distance) || !Number.isFinite(waypoints) || waypoints < 2) return '—';
  const spacing = distance / (waypoints - 1);
  if (!Number.isFinite(spacing) || spacing <= 0) return '—';
  return `≈ ${spacing >= 100 ? Math.round(spacing / 10) * 10 : Math.round(spacing)} m`;
}

export function fmtTime(iso: string | number | undefined): string {
  if (!iso) return '—';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '—';
  return d.toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit', second: '2-digit' });
}

export function fmtCoord(lon: number, lat: number): string {
  return `${lon.toFixed(5)}, ${lat.toFixed(5)}`;
}

export type Tone = 'ok' | 'warn' | 'danger' | 'info' | '';

export interface StatusMeta {
  /** 界面文案 */
  text: string;
  /** 标签 / 状态点的语义色（对应 main.css 的 .tag.xxx / .dot.xxx） */
  tone: Tone;
  /** 地图上的图标颜色（Cesium 不吃 CSS 变量，只能给字面量） */
  color: string;
}

/**
 * 无人机状态的**唯一**口径。
 * 以前右栏 statusDot/statusTag、地图 UAV_COLORS、STATUS_TEXT 各写一套，
 * `returning`（返航中）在地图是紫色、在右栏却是灰点 —— 现在统一从这里取。
 */
export const STATUS_META: Record<string, StatusMeta> = {
  idle: { text: '待命', tone: 'ok', color: '#2563eb' },
  assigned: { text: '已分配', tone: 'warn', color: '#f59e0b' },
  in_flight: { text: '飞行中', tone: 'ok', color: '#16a34a' },
  returning: { text: '返航中', tone: 'info', color: '#8b5cf6' },
  maintenance: { text: '维护', tone: 'danger', color: '#ef4444' },
  offline: { text: '离线', tone: '', color: '#94a3b8' },
};

export function statusMeta(status: string): StatusMeta {
  return STATUS_META[status] ?? { text: status, tone: '', color: '#94a3b8' };
}

export const STATUS_TEXT: Record<string, string> = Object.fromEntries(
  Object.entries(STATUS_META).map(([key, meta]) => [key, meta.text]),
);

export const PRIORITY_TEXT: Record<string, string> = {
  low: '低',
  medium: '中',
  high: '高',
  urgent: '紧急',
};

export const RISK_TEXT: Record<string, string> = {
  low: '低',
  medium: '中',
  high: '高',
  critical: '严重',
};

export function escapeHtml(text: string): string {
  return text.replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]!);
}
