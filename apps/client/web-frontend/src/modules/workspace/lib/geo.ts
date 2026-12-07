// 坐标换算 — 空域模型局部米制 ↔ WGS84 经纬度
//
// 后端给 UAV / 任务点的坐标是「EPSG:32646 减去模型原点」的局部米制，
// 地图只认经纬度，所以统一在这里换。

import proj4 from 'proj4';
import type { AirspaceModel } from '@/api/types';

const UTM = '+proj=utm +zone=46 +datum=WGS84 +units=m +no_defs';

proj4.defs('EPSG:32646', UTM);

export interface LonLat {
  lon: number;
  lat: number;
}

export function localToLonLat(
  x: number,
  y: number,
  frame: AirspaceModel['frame'] | null | undefined,
): LonLat | null {
  if (!frame) return null;
  const [lon, lat] = proj4('EPSG:32646', 'EPSG:4326', [
    frame.originX + x,
    frame.originY + y,
  ]) as [number, number];
  if (!Number.isFinite(lon) || !Number.isFinite(lat)) return null;
  return { lon, lat };
}

export function lonLatToLocal(
  lon: number,
  lat: number,
  frame: AirspaceModel['frame'] | null | undefined,
): { x: number; y: number } | null {
  if (!frame) return null;
  const [easting, northing] = proj4('EPSG:4326', 'EPSG:32646', [lon, lat]) as [number, number];
  return { x: easting - frame.originX, y: northing - frame.originY };
}

/** 球面距离（米） */
export function distanceM(a: LonLat, b: LonLat): number {
  const R = 6371008.8;
  const toRad = Math.PI / 180;
  const dLat = (b.lat - a.lat) * toRad;
  const dLon = (b.lon - a.lon) * toRad;
  const h =
    Math.sin(dLat / 2) ** 2 +
    Math.cos(a.lat * toRad) * Math.cos(b.lat * toRad) * Math.sin(dLon / 2) ** 2;
  return 2 * R * Math.asin(Math.sqrt(h));
}
