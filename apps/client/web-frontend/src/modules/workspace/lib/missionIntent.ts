import type { ParsedTask } from '@/api/types';

type Point = Pick<ParsedTask, 'place' | 'required_sensors' | 'allowed_models' | 'required_uavs' | 'payload_weight'>;

/** Only a stated origin can turn a mission point into the departure point. */
export function isDirectRoute(text: string, points: Point[]): boolean {
  if (points.length !== 2) return false;
  if (points.some(p => p.payload_weight > 0 || (p.required_uavs ?? 1) > 1 ||
    p.allowed_models?.length || Object.values(p.required_sensors ?? {}).some(Boolean))) return false;
  if (/巡检|巡查|测绘|监测|采集|配送|送货|分配|调度|执行任务/.test(text)) return false;

  const [first, last] = points.map(p => p.place?.trim());
  if (first && last) {
    const i = text.indexOf(first);
    const j = text.indexOf(last, i + first.length);
    if (i < 0 || j < 0) return false;
    const between = text.slice(i + first.length, j);
    if (/先去|先到|依次|途经|再去|再到|然后/.test(text)) return false;
    return /出发|起飞|→|->|终点/.test(between) ||
      /^\s*(飞往|飞到|前往|驶向)\s*$/.test(between) ||
      (/从|自|起点/.test(text.slice(0, i)) && /到|至|飞往|前往/.test(between)) ||
      (/^\s*(到|至)\s*$/.test(between) && /航线|路线|路径|航迹/.test(text));
  }
  return /(?:从|起点).+?(?:飞往|前往|飞到|到|至|终点)|→|->/.test(text);
}
