import { allocationPayload } from './allocation-loader';
import { selectAllocationAlgorithm } from '@/agents/workers/allocation/algorithm-selector';

jest.mock('@/db', () => ({}));

const fleet = [{
  airframeModel: 'Rescue', sensors: { thermal_width_px: 640 },
  id: 'u', z: 75, position: [120, 30] as [number, number], speed: 15,
  battery: 300, maxPayload: 2, status: 'idle',
}];
const jobs = [{
  requiredUavs: 1, allowedModels: ['Rescue'], requiredSensors: { thermal_width_px: 320 },
  id: 't', position: [120.001, 30.001] as [number, number],
  priority: 'high', payloadWeight: 1, timeLimit: 300, status: 'pending',
}];

test('preserves the local metric frame and Python field names', () => {
  const result = allocationPayload(['u'], ['t'], fleet, jobs);
  expect(result.uavs[0]).toMatchObject({ position: {x: 120, y: 30, z: 75}, max_payload: 2 });
  expect(result.uavs[0]).toMatchObject({ airframe_model: 'Rescue', sensors: { thermal_width_px: 640 } });
  expect(result.tasks[0]).toMatchObject({ required_uavs: 1, allowed_models: ['Rescue'], required_sensors: { thermal_width_px: 320 } });
  expect(result.tasks[0].position.x).toBe(120.001);
  expect(result.tasks[0].position.y).toBe(30.001);
  expect(result.tasks[0]).toMatchObject({ payload_weight: 1, time_limit: 300 });
});

test('rejects unknown, repeated and busy resources', () => {
  expect(() => allocationPayload(['x'], ['t'], fleet, jobs)).toThrow();
  expect(() => allocationPayload(['u', 'u'], ['t'], fleet, jobs)).toThrow();
  expect(() => allocationPayload(['u'], ['t'], [{...fleet[0], status: 'in_flight'}], jobs)).toThrow();
});

test('explicit MPNN requests pass through, default delegates to MPNN auto', () => {
  for (const requested of ['mpnn_multi', 'mpnn_hungarian', 'mpnn_greedy']) {
    expect(selectAllocationAlgorithm({requested})).toBe(requested);
  }
  expect(selectAllocationAlgorithm({})).toBe('auto');
});
