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
  /** z = 实际执行的终点高度（楼内 → 楼顶 + 10 m；空地未给高度 → 10 m） */
  goal: { x: number; y: number; z: number; lon: number; lat: number };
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

/** 多点航线里的一段：去程某个停靠点，或返航段 */
export interface PlanRouteLeg {
  index: number;
  kind: 'go' | 'return';
  /** 去程对应输入 stops 的下标（0 起）；返航段为 null */
  targetIndex: number | null;
  from: { lon: number; lat: number; x: number; y: number };
  to: { lon: number; lat: number; x: number; y: number };
  distance: number;
  estimatedTime: number;
  waypointCount: number;
  obstacleCount: number;
  algorithm: string;
  waypoints: PlanWaypoint[];
}

/** POST /api/v1/airspace/plan-route 的返回：一架机依次飞多个点（+ 可选返航） */
export interface PlanRouteResult {
  modelId: string;
  uavId: string;
  taskId: string;
  algorithm: string;
  flightAltitude: number | null;
  returnToStart: boolean;
  totalDistance: number;
  estimatedTime: number;
  waypointCount: number;
  stops: Array<{ index: number; lon: number; lat: number; x: number; y: number }>;
  legs: PlanRouteLeg[];
  waypoints: PlanWaypoint[];
}

export interface SensorRatings {
  rgb_mp?: number;
  thermal_width_px?: number;
  lidar_points_per_s?: number;
  multispectral_bands?: number;
  rtk?: boolean;
}

export interface Uav {
  base_id?: string | null;
  sensors?: SensorRatings;
  airframe_model?: string | null;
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
  required_uavs?: number;
  allowed_models?: string[];
  required_sensors?: SensorRatings;
  id: string;
  name: string;
  place: string | null;
  /** 这个点由第几架机负责（1 起）；没说则为 null */
  craft?: number | null;
  poi: PoiHit | null;
  position: { x: number; y: number; z: number };
  priority: string;
  payload_weight: number;
  time_limit: number | null;
  positionSource: string;
  coordinateMissing: boolean;
}

/** 一架机的编队任务：后端按「哪架飞哪些点」锁定好的结果 */
export interface CraftAssignment {
  /** 架号，1 起 */
  index: number;
  uavId: string;
  /** tour=依次飞多点；single=只去一个点 */
  mode: 'tour' | 'single';
  returnHome: boolean;
  tasks: Array<{
    id: string;
    name: string;
    place: string | null;
    position: { x: number; y: number; z: number };
    cost: number;
  }>;
}

export interface AllocateRequestPayload {
  uavs: Array<{
    airframe_model?: string | null;
    sensors?: SensorRatings;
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
    required_uavs?: number;
    allowed_models?: string[];
    required_sensors?: SensorRatings;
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
  /** 句子里提到的机数（"一架"→1）；没说为 null */
  uavCount?: number | null;
  /** 本次实际派出的机数（后端已按点名数量裁过 request.uavs） */
  fleetSize?: number;
  /** 用户点名「哪架飞哪些点」时的精确指派；非空表示别让分配器重新分车 */
  crafts?: CraftAssignment[];
  /** crafts 覆盖了全部任务（可以按锁定结果直接执行） */
  preciseAssignment?: boolean;
  /** 一架机依次飞完所有点（单机多点巡回），不要丢给分配器分车 */
  singleCraftTour?: boolean;
  /** 巡回末尾是否补返航段 */
  returnHome?: boolean;
  /** LLM 没吐结果、降级成规则解析 */
  degraded?: boolean;
  /** 句子里识别到的飞行高度（米）；没说为 null —— 前端会弹框问 */
  altitude?: number | null;
  allocation?: AllocationResult;
}

/** 422 里带回来的单个任务点：前端弹框逐点补位置与高度 */
export interface ClarifyTaskInfo {
  /** 在解析结果 tasks 里的下标，回传 locations 时按它对位 */
  index: number;
  name: string;
  place: string | null;
  /** 命中地名库时的经纬度；没命中为 null，用 x/y 自行换算 */
  lon: number | null;
  lat: number | null;
  x: number;
  y: number;
  z: number;
  suggestions: string[];
  resolved: boolean;
  /** 模型解析出的载荷（kg）；弹框据此回显，用户可改 */
  payload_weight: number;
}

/** POST /nl/parse 的 422 报文体：地名没落地时让前端弹框补点 */
export interface ParseClarifyPayload {
  message: string;
  unrecognized: string[];
  suggestions: Array<{ index: number; place: string; suggestions: string[] }>;
  tasks: ClarifyTaskInfo[];
}

export interface TaskAllocation {
  uav_id: string;
  task_id: string;
  estimated_cost: number;
}

/** 一个架次：一次出航串飞若干点后返回基地（后端 /tasks/allocate 的 sorties） */
export interface SortieOut {
  uav_id: string;
  task_ids: string[];
  go_distance: number;
  return_distance: number;
  total_distance: number;
  total_duration: number;
  total_energy: number;
  feasible: boolean;
}

export interface AllocationResult {
  allocations: TaskAllocation[];
  unassigned_tasks: string[];
  /** 未分配原因：硬约束不可行 / 运力不足 */
  unassigned_reasons?: Record<string, string[]>;
  /** 架次：哪个机按什么顺序飞哪些点（旧后端可能没有） */
  sorties?: SortieOut[];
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
  capability_ok: boolean;
  success_prob?: number | null;
  utility?: number | null;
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
  /** 周边 8 m 内最高建筑（空地判断用） */
  nearby_max_m?: number;
  /** 自动终点高度：楼内 楼顶+10；空地 周边最高楼+10（至少 10） */
  auto_alt_m?: number;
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
