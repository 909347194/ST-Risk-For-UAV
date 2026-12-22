import { describe, expect, it } from 'vitest';
import { isDirectRoute } from './missionIntent';

const points = ['罗布林卡', '西藏博物馆'].map(place => ({ place, payload_weight: 0 }));

describe('mission departure', () => {
  it.each([
    '安排无人机对罗布林卡进行三维测绘，要求配备每秒30万点的激光雷达和RTK定位设备，同时对西藏博物馆进行多光谱监测，要求至少6个波段，飞行高度90米。',
    '帮我规划罗布林卡和西藏博物馆两个点的巡检航线',
    '先去罗布林卡，再到西藏博物馆',
    '罗布林卡、西藏博物馆，90米',
  ])('keeps both destinations for allocation: %s', text => {
    expect(isDirectRoute(text, points)).toBe(false);
  });
  it('only accepts two explicitly connected endpoints without task requirements', () => {
    const text = '从罗布林卡飞往西藏博物馆，高度90米';
    expect(isDirectRoute(text, points)).toBe(true);
    expect(isDirectRoute(text, [...points, points[0]])).toBe(false);
    expect(isDirectRoute(text, [{ ...points[0], required_sensors: { rtk: true } }, points[1]])).toBe(false);
    expect(isDirectRoute('前往罗布林卡', points.slice(0, 1))).toBe(false);
  });
});
