// 前端用到的后端数据类型（以 Node / Python 实际返回为准）

export interface GeoPoint {
  lon: number;
  lat: number;
  alt: number;
}

export interface AirspaceModel {
  id: string;
  name: string;
  source: string;
  obstacleCount: number;
  footprintAreaM2: number;
  maxHeightM: number | null;
  p50HeightM: number | null;
  p95HeightM: number | null;
  gridResM: number;
  builtCellCount: number;
  frame: {
    srid: number;
    originLon: number;
    originLat: number;
    originX: number;
    originY: number;
  };
  bounds: { xMin: number; xMax: number; yMin: number; yMax: number };
}

export interface AirspaceModelDetail extends AirspaceModel {
  bbox: { lonMin: number; lonMax: number; latMin: number; latMax: number };
  heightSlices: Record<string, number>;
  params: Record<string, unknown>;
  notes: string | null;
}

export interface PlanWaypoint {
  x: number;
  y: number;
  z: number;
  lon: number | null;
  lat: number | null;
  arrivalTime: number;
}

export interface PlanResult {
  modelId: string;
  algorithm: string;
  flightAltitude: number | null;
  obstacleCount: number;
  circleCount: number;
  boundsLocal: { x_min: number; x_max: number; y_min: number; y_max: number };
  start: { x: number; y: number; lon: number; lat: number };
  goal: { x: number; y: number; lon: number; lat: number };
  plan: {
    uavId: string;
    taskId: string;
    totalDistance: number;
    estimatedTime: number;
    waypointCount: number;
    waypoints: PlanWaypoint[];
    degraded?: boolean;
    failure_code?: string | null;
    metrics?: Record<string, number | string | null> | null;
  };
}

export interface Uav {
  id: string;
  position: { x: number; y: number; z: number };
  speed: number;
  max_payload: number;
  battery: number;
  status: string;
}

export interface PoiHit {
  id: string;
  name: string;
  category: string;
  lon: number;
  lat: number;
  x: number;
  y: number;
  match?: string;
}

export interface ParsedTask {
  id: string;
  name: string;
  place: string | null;
  poi: PoiHit | null;
  position: { x: number; y: number; z: number };
  priority: string;
  payload_weight: number;
  time_limit: number | null;
  positionSource: string;
  coordinateMissing: boolean;
}

export interface AllocateRequestPayload {
  uavs: Array<{
    id: string;
    position: { x: number; y: number; z: number };
    speed: number;
    max_payload: number;
    battery: number;
    status: string;
  }>;
  tasks: Array<{
    id: string;
    position: { x: number; y: number; z: number };
    priority: string;
    payload_weight: number;
    time_limit: number | null;
  }>;
  stations: Array<{ id: string; position: { x: number; y: number; z: number }; power: number; slots: number }>;
  algorithm: string;
  params: Record<string, unknown> | null;
  energy_strategy: string;
}

export interface ParseResult {
  instruction: string;
  model: string;
  scenario: Record<string, unknown>;
  tasks: ParsedTask[];
  request: AllocateRequestPayload;
  fields: Record<string, { value: unknown; evidence: string[] }>;
  unsupported: boolean;
  unsupportedReason: string | null;
  warnings: string[];
  allocation?: AllocationResult;
}

export interface TaskAllocation {
  uav_id: string;
  task_id: string;
  estimated_cost: number;
}

export interface AllocationResult {
  allocations: TaskAllocation[];
  unassigned_tasks: string[];
  algorithm_used: string;
  recharge_plans: Array<{
    uav_id: string;
    feasible: boolean;
    total_time: number;
    total_energy: number;
    charges: Array<{ station_id: string; charge_wh: number; arrive_time: number; leave_time: number }>;
  }>;
}

export interface AdaptabilityResult {
  uav_id: string;
  task_id: string;
  capable: boolean;
  payload_ok: boolean;
  battery_ok: boolean;
  range_ok: boolean;
  time_ok: boolean;
  score: number;
  reasons: string[];
}

export interface RiskAssessmentResult {
  assessment: {
    uav_id: string;
    task_id: string;
    risk_level: string;
    collision_risk: number;
    weather_risk: number;
    battery_risk: number;
    overall_score: number;
    details: string[];
  };
  pass_check: boolean;
}

export interface ClearanceResult {
  modelId: string;
  lon: number;
  lat: number;
  clearance_m: number;
  x: number;
  y: number;
}

export interface SpaceMeta {
  id: string;
  title: string;
  createdAt: string;
  updatedAt: string;
  messageCount?: number;
}

export type ChatRole = 'user' | 'assistant' | 'system';

export interface ChatMessage {
  id: string;
  role: ChatRole;
  text: string;
  ts: string;
  kind?: 'text' | 'plan' | 'allocate' | 'error' | 'info';
  meta?: Record<string, unknown>;
}

export interface SpaceEvent {
  ts: string;
  action: string;
  status: 'ok' | 'fail';
  detail?: string;
  space?: string;
}
