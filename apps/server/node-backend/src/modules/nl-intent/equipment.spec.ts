import { NlIntentService } from './nl-intent.service';
import { equipmentFleet, placeEquipment, readEquipment } from './equipment';
import { ParseRequestDto } from './dto/parse-request.dto';

test('converts physical units and preserves explicit model restrictions', () => {
  expect(readEquipment('指定机型 M30，热成像640×512，4800万像素，激光雷达30万点/秒，6波段多光谱，RTK')).toEqual({
    allowed_models: ['M30'],
    required_sensors: { thermal_width_px: 640, rgb_mp: 48, lidar_points_per_s: 300000, multispectral_bands: 6, rtk: true },
  });
  expect(readEquipment('普通巡检，无需RTK').required_sensors).toEqual({});
});

test('crew selection keeps enough equipped aircraft even when others are nearer', () => {
  const fleet = [false, true, true].map((rtk, i) => ({
    id: String(i), position: { x: i, y: 0, z: 0 }, sensors: { rtk }, speed: 10, max_payload: 2,
    battery: 500, status: 'idle', base_id: null, sortie_count: 0,
  }));
  const jobs = [{ payload_weight: 1, required_uavs: 2, required_sensors: { rtk: true } }];
  expect(equipmentFleet(fleet, jobs, 2).map(u => u.id)).toEqual(['1', '2']);
});

test('rejects invalid sensor units, crew sizes and unsupported attributes', () => {
  for (const bad of [{ required_uavs: 0 }, { required_sensors: { thermal_width_px: -1 } },
    { required_sensors: { invalid: 1 } }]) {
    expect(ParseRequestDto.safeParse({ instruction: '巡检', locations: [{ x: 1, y: 2, ...bad }] }).success).toBe(false);
  }
});

test('派三架保留全部待命候选，由 MPNN 在可行边上落实出勤数量', async () => {
  const fleet = Array.from({ length: 10 }, (_, i) => ({
    id: String(i), position: { x: 0, y: 0, z: 0 }, speed: 15,
    battery: 900, status: 'idle', max_payload: 4, sortie_count: 0, base_id: null,
    sensors: { rgb_mp: i === 0 ? 100 : 48, thermal_width_px: i === 0 ? 800 : 0, rtk: true },
  }));
  const args = {
    scenario: { access_mode: 'multi' },
    tasks: [{ rgb_mp: 48 }, { thermal_width_px: 640 }, { rtk: true }].map(
      (required_sensors, i) => ({ name: String(i), x: i * 100, y: 20, required_sensors }),
    ),
  };
  const service = new NlIntentService(
    { describe: () => ({}) } as never,
    { findCandidateUavs: async () => fleet, findStations: async () => [] } as never,
    { resolve: async () => new Map() } as never,
    { upsertMany: async () => 3 } as never,
    {} as never,
  );
  Object.assign(service, { callLlm: async () => ({ args, degraded: false }) });
  const { request, uavCount } = await service.parse('派三架无人机巡检三个地点，飞行高度100米');
  expect(uavCount).toBe(3);
  expect(request.params).toEqual({ fleet_size: 3 });
  expect(request.require_all_uavs).toBe(true);
  expect(new Set(request.uavs.map(u => u.id)).size).toBe(10);
});

test('测绘和监测的后置设备要求分别归属对应目的地', () => {
  const text = '安排无人机对罗布林卡进行三维测绘，要求配备每秒30万点的激光雷达和RTK定位设备，同时对西藏博物馆进行多光谱监测，要求至少6个波段，飞行高度90米。';
  const places = ['罗布林卡', '西藏博物馆'];
  expect(places.map(p => placeEquipment(text, places, p).required_sensors)).toEqual([
    { lidar_points_per_s: 300000, rtk: true }, { multispectral_bands: 6 },
  ]);
});
