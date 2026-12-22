import { inArray, sql } from 'drizzle-orm';
import { db, tasks, uavs } from '@/db';
import type { AllocationPayloadLoader } from '@/agents/workers/allocation/allocation.runtime';

type UavRow = Omit<typeof uavs.$inferSelect, 'baseId'> & { z?: number };
type TaskRow = typeof tasks.$inferSelect & { z?: number };

function ordered<T extends { id: string }>(ids: string[], rows: T[]) {
  const byId = new Map(rows.map(row => [row.id, row]));
  if (!ids.length || new Set(ids).size !== ids.length) {
    throw new Error('Allocation requires non-empty, unique IDs');
  }
  return ids.map(id => {
    const row = byId.get(id);
    if (!row) throw new Error(`Unknown allocation ID: ${id}`);
    return row;
  });
}

// The workspace stores local metric coordinates in PostGIS POINTZ, including altitude.
export function allocationPayload(
  uavIds: string[], taskIds: string[], fleet: UavRow[], jobs: TaskRow[],
) {
  const selected = ordered(uavIds, fleet);
  const requested = ordered(taskIds, jobs);
  function point([x, y]: [number, number], z = 0) {
    if (![x, y, z].every(Number.isFinite)) throw new Error('Invalid local position');
    return { x, y, z };
  }
  return {
    uavs: selected.map(u => {
      if (u.status !== 'idle') throw new Error(`UAV unavailable: ${u.id}`);
      return {
        airframe_model: u.airframeModel, sensors: u.sensors,
        id: u.id, position: point(u.position, u.z), speed: u.speed,
        max_payload: u.maxPayload, battery: u.battery, status: u.status,
      };
    }),
    tasks: requested.map(t => {
      if (t.status !== 'pending') throw new Error(`Task unavailable: ${t.id}`);
      return {
        required_uavs: t.requiredUavs, allowed_models: t.allowedModels, required_sensors: t.requiredSensors,
        id: t.id, position: point(t.position, t.z), priority: t.priority,
        payload_weight: t.payloadWeight, time_limit: t.timeLimit,
      };
    }),
  };
}

export const allocationLoader: AllocationPayloadLoader = {
  async load(uavIds, taskIds, signal) {
    signal?.throwIfAborted();
    const [fleet, jobs] = await Promise.all([
      db.select({
        id: uavs.id, speed: uavs.speed, battery: uavs.battery, status: uavs.status,
        maxPayload: uavs.maxPayload, sensors: uavs.sensors, airframeModel: uavs.airframeModel,
        position: sql<[number, number]>`json_build_array(ST_X(${uavs.position}), ST_Y(${uavs.position}))`,
        z: sql<number>`COALESCE(ST_Z(${uavs.position}), 0)`,
      }).from(uavs).where(inArray(uavs.id, uavIds)),
      db.select({
        id: tasks.id, priority: tasks.priority, status: tasks.status, timeLimit: tasks.timeLimit,
        requiredUavs: tasks.requiredUavs, payloadWeight: tasks.payloadWeight, allowedModels: tasks.allowedModels, requiredSensors: tasks.requiredSensors,
        position: sql<[number, number]>`json_build_array(ST_X(${tasks.position}), ST_Y(${tasks.position}))`,
        z: sql<number>`COALESCE(ST_Z(${tasks.position}), 0)`,
      }).from(tasks).where(inArray(tasks.id, taskIds)),
    ]);
    signal?.throwIfAborted();
    return allocationPayload(uavIds, taskIds, fleet, jobs);
  },
};
