import type { Requirements } from './dto/parse-request.dto';
import type { UavRow } from './repositories/resource.repo';

type Job = Requirements & { payload_weight: number };

export function supports(u: UavRow, t: Job): boolean {
  if (t.allowed_models?.length && !t.allowed_models.includes(u.airframe_model ?? '')) return false;
  const ratings = u.sensors ?? {};
  return u.max_payload >= t.payload_weight && Object.entries(t.required_sensors ?? {}).every(
    ([key, min]) => Number(ratings[key as keyof typeof ratings] ?? 0) >= Number(min),
  );
}

// Preserve the existing proximity/rotation order for ties. Cover rare requirements first.
export function equipmentFleet(fleet: UavRow[], tasks: Job[], count: number): UavRow[] {
  const candidates = tasks.map(t => fleet.filter(u => supports(u, t)));
  const demand = tasks.map(t => t.required_uavs ?? 1);
  const selected: UavRow[] = [];
  const remaining = [...fleet];
  while (selected.length < count && remaining.length) {
    const score = (u: UavRow) => candidates.reduce(
      (sum, group, i) => sum + (demand[i] > 0 && group.includes(u) ? demand[i] / group.length : 0), 0,
    );
    const best = remaining.reduce((a, b) => score(b) > score(a) ? b : a);
    selected.push(best);
    remaining.splice(remaining.indexOf(best), 1);
    candidates.forEach((group, i) => { if (group.includes(best)) demand[i] -= 1; });
  }
  return selected;
}

/** Explicit single-point specifications when the model omits equipment. */
export function readEquipment(text: string): Requirements {
  const sensors: NonNullable<Requirements['required_sensors']> = {};
  if (/热成像|红外测温/.test(text)) {
    const width = text.match(/(\d+)\s*[xX×*]\s*\d+|(?:热成像|红外测温)(?:宽度)?\s*(\d+)|(\d+)\s*像素热成像/);
    sensors.thermal_width_px = Number(width?.[1] ?? width?.[2] ?? width?.[3] ?? 1);
  }
  if (/\bRTK\b/i.test(text) && !/(无需|不用|不需要)\s*RTK/i.test(text)) sensors.rtk = true;
  const rgb = text.match(/(\d+(?:\.\d+)?)\s*(万像素|MP\b)/i);
  if (rgb) sensors.rgb_mp = Number(rgb[1]) / (rgb[2] === '万像素' ? 100 : 1);
  if (/激光雷达|LiDAR/i.test(text)) {
    const rate = text.match(/每秒\s*(\d+(?:\.\d+)?)\s*(万)?点/) ??
      text.match(/(\d+(?:\.\d+)?)\s*(万)?点\s*(?:\/秒|每秒)/);
    sensors.lidar_points_per_s = rate ? Number(rate[1]) * (rate[2] ? 10000 : 1) : 1;
  }
  if (/多光谱/.test(text)) sensors.multispectral_bands = Number(text.match(/(\d+)\s*(?:个)?波段/)?.[1] ?? 1);
  const model = text.match(/(?:限定机型|指定机型|机型仅限|只允许机型)[为：:\s]*([\w.-]+)/);
  return { required_sensors: sensors, allowed_models: model ? [model[1]] : [] };
}

// Keep specifications following a comma with their place until the next place starts.
export function placeEquipment(text: string, places: string[], place: string): Requirements {
  if (places.length === 1) return readEquipment(text);
  const start = text.indexOf(place);
  if (start < 0) return {};
  const next = places.map(p => text.indexOf(p, start + place.length)).filter(i => i >= 0);
  return readEquipment(text.slice(start, Math.min(text.length, ...next)));
}
