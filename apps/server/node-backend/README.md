# ST-Risk UAV — Node.js NestJS Backend

Agent 服务，负责编排业务流程、数据持久化，并调用 Python 后端完成算法计算。

> 本服务同时承载两条能力线：**Agent 编排**（Planner/Worker，入口 `POST /api/v1/dispatch`，
> 架构见 `src/ARCHITECTURE.md`）与**业务接口**（空域规划 / 自然语言意图 / 任务派发，
> 见下文 API 章节）。两条线共用同一套 db/models 与 Python 客户端。

## 技术栈

| 项 | 技术 |
|---|------|
| 语言 | TypeScript ≥ 5.7 |
| 框架 | NestJS 11 |
| 数据校验 | Zod |
| ORM | Drizzle ORM |
| 数据库 | PostgreSQL + PostGIS + pgvector |
| 测试 | Jest |
| 包管理 | pnpm（monorepo workspace） |

## 快速开始

```bash
# 安装依赖（monorepo 根目录执行）
pnpm install

# 启动开发服务
pnpm run dev:node

# 构建
pnpm run build:node

# Lint
pnpm run lint:node

# 测试
pnpm run test:node

# 数据库迁移
pnpm run db:generate   # 生成迁移
pnpm run db:migrate    # 执行迁移
```

服务默认运行在 http://localhost:3000，API 前缀 `/api/v1`。

> **`dev` 为什么不用 `nest start --watch`**：`nest-cli.json` 开着 `deleteOutDir`，启动时会清空 `dist`；
> 而 `tsconfig` 是 `incremental`、`tsconfig.tsbuildinfo` 又落在 `dist` 外面，tsc 认为产物都是最新的，
> 于是一个文件都不发 → 启动报 `Cannot find module ...\dist\main`。另外 `@/*` 别名在运行期没人改写。
>
> 所以 `dev` 走 `scripts/dev.cjs`：删掉 `tsconfig.tsbuildinfo` → 全量编译一次（含 `tsc-alias`）→
> 并行跑 `tsc --watch` + `tsc-alias --watch` + `node --watch dist/main.js`（挂 `scripts/alias-register.cjs` 兜底别名）。

## 架构

### 请求流转

```mermaid
sequenceDiagram
    participant Client
    participant Controller as controller
    participant Pipe as Zod Pipe
    participant Service as service
    participant Repo as repository
    participant DB as PostgreSQL
    participant Py as Python 后端

    Client->>Controller: POST /api/v1/agent/execute
    Controller->>Pipe: 校验请求体 (Zod)
    Pipe-->>Controller: 通过
    Controller->>Service: executeTask(uavId, taskId, instruction)
    Service->>Repo: 查询/持久化
    Repo->>DB: SQL
    DB-->>Repo: 结果
    Service->>Py: 调用算法 (HTTP)
    Py-->>Service: 算法结果
    Service-->>Controller: 返回结果
    Controller-->>Client: JSON
```

### 分层总览

```mermaid
graph TB
    subgraph modules["modules/ — 功能模块"]
        M1[agent]
        M2[common]
    end

    subgraph layer["每个模块内聚"]
        C[controller] --> S[service]
        S --> R[repository]
        S -->|调用| CL[clients/]
        C -.->|校验| D[dto/ + Zod]
    end

    subgraph infra["基础设施"]
        CL -->|HTTP| PY[Python FastAPI]
        DB[db/ + Drizzle] --> R
        SHARED[shared-ts] -.->|类型| S
        SHARED -.->|类型| D
    end

    style modules fill:#e3f2fd
    style infra fill:#f3e5f5
```

### 目录结构

```
src/
├── main.ts                            # 启动入口（优雅启动/退出）
│
├── app/
│   ├── app.module.ts                  #   根模块
│   └── index.ts
│
├── shared/                            # 横切关注点
│   ├── pipes/
│   │   └── zod.pipe.ts               #   Zod 校验管道
│   └── index.ts
│
├── clients/                           # 外部服务客户端
│   ├── python-backend/
│   │   └── client.ts                  #   Python FastAPI HTTP 客户端
│   └── index.ts
│
├── db/                                # 数据库层（Drizzle ORM）
│   ├── engine.ts                      #   数据库实例
│   ├── index.ts
│   └── models/
│       ├── uav.ts                     #   UAV 表
│       ├── task.ts                    #   Task 表
│       ├── flight-log.ts             #   飞行轨迹表
│       └── index.ts
│
└── modules/                           # 功能模块（内聚）
    ├── common/
    │   ├── common.module.ts
    │   └── common.controller.ts       #   GET /health
    └── agent/
        ├── agent.module.ts
        ├── agent.controller.ts        #   POST /agent/execute
        ├── agent.service.ts           #   编排逻辑
        ├── dto/
        │   └── agent-task.dto.ts      #   Zod 校验
        └── repositories/
            └── agent.repo.ts

    └── airspace/                     # 空域模型 + 规划编排
        ├── airspace.module.ts
        ├── airspace.controller.ts     #   GET /airspace/models · POST /airspace/plan
        ├── airspace.service.ts        #   取障碍圆 → 调 Python → 航点回经纬度
        ├── dto/
        │   └── airspace-plan.dto.ts
        └── repositories/
            └── airspace.repo.ts       #   PostGIS 查询（ST_Transform / 空域表）

    └── nl-intent/                    # 自然语言 → 分配报文
        ├── nl-intent.module.ts
        ├── nl-intent.controller.ts    #   POST /nl/parse · GET /nl/health
        ├── nl-intent.service.ts       #   LLM 理解 → 读库拼装 → 可选代调 Python
        ├── dto/
        │   └── parse-request.dto.ts
        ├── llm/
        │   ├── prompt.ts              #   意图识别 system prompt
        │   ├── scenario.tool.ts       #   emit_plan 工具 schema（TypeBox）
        │   ├── pi-ai.factory.ts       #   provider/model 由 env 决定
        │   └── esm.ts                 #   CJS 工程里加载 ESM-only 包
        └── repositories/
            ├── resource.repo.ts       #   读 uavs / charging_stations
            ├── poi.repo.ts            #   地名 → pois 表 → 经纬度 + 局部米制
            └── task.repo.ts           #   解析出的任务 upsert 回 tasks 表
```

### 各层职责

| 层 | 目录 | 职责 |
|---|------|------|
| 模块 | `modules/` | 功能内聚：controller + service + repository + dto |
| 共享 | `shared/` | 横切关注点：pipes、guards、interceptors |
| 客户端 | `clients/` | 调用外部服务（Python 后端） |
| 数据库 | `db/` | Drizzle ORM 引擎 + 模型 |

## API 端点

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/health` | 健康检查 |
| POST | `/agent/execute` | 执行 Agent 任务 |

### PythonBackendClient 方法

| 方法 | 说明 |
|------|------|
| `get<T>(path)` | 通用 GET 请求 |
| `post<T>(path, body)` | 通用 POST 请求 |
| `planPath(params)` | 调用航线规划 |
| `allocateTasks(params)` | 调用任务分配 |
| `assessRisk(params)` | 调用风险评估 |
| `evaluateAdaptability(params)` | 调用适配评估 |

## ORM 模型

```mermaid
erDiagram
    uavs {
        text id PK
        geometry position "POINT (PostGIS)"
        real speed
        real max_payload
        real battery
        text status
    }
    tasks {
        text id PK
        geometry position "POINT (PostGIS)"
        text priority
        real payload_weight
        integer time_limit
        text status
    }
    flight_logs {
        text id PK
        text uav_id FK
        geometry track "LINESTRING (PostGIS)"
        vector embedding "pgvector 128维"
        timestamp start_time
        timestamp end_time
        real total_distance
    }
```

## 模块内聚原则

每个功能模块内部包含完整的请求处理链：

```mermaid
graph LR
    subgraph modules/agent/
        C[controller.ts] -->|调用| S[service.ts]
        S -->|读写| R[repositories/]
        C -.->|校验| D[dto/]
    end

    S -->|调用| CL[clients/]
    R -->|使用| DB[db/]

    style modules/agent/ fill:#e8f5e9
```

新增功能模块时，在 `modules/` 下创建目录，包含 controller + service + dto + repositories 四个文件，然后在 `app.module.ts` 注册即可。

## 开发新接口

以「无人机管理」模块为例。

### 流程

```mermaid
flowchart TD
    A[1. 定义共享类型] --> B[2. 创建 DTO]
    B --> C[3. 实现 Repository]
    C --> D[4. 实现 Service]
    D --> E[5. 编写 Controller]
    E --> F[6. 注册 Module]
    F --> G[7. 测试验证]

    style A fill:#e1f5fe
    style B fill:#fff3e0
    style C fill:#fff3e0
    style D fill:#fff3e0
    style E fill:#e8f5e9
    style F fill:#e8f5e9
    style G fill:#fce4ec
```

### Step 1 — 定义共享类型

```typescript
// packages/shared-ts/src/domain/models.ts
export interface UAV {
  id: string;
  position: Position;
  speed: number;
  maxPayload: number;
  battery: number;
  status: UAVStatus;
}
```

### Step 2 — 创建 DTO

```typescript
// src/modules/uav/dto/create-uav.dto.ts
import { z } from 'zod';

export const CreateUavDto = z.object({
  id: z.string(),
  x: z.number(),
  y: z.number(),
  z: z.number().default(0),
  speed: z.number().positive(),
  maxPayload: z.number().nonnegative(),
  battery: z.number().positive(),
});

export type CreateUavInput = z.infer<typeof CreateUavDto>;
```

### Step 3 — 实现 Repository

```typescript
// src/modules/uav/repositories/uav.repo.ts
import { Injectable } from '@nestjs/common';
import { db } from '@/db';
import { uavs } from '@/db/models';

@Injectable()
export class UavRepository {
  async save(uav: UAV): Promise<UAV> {
    await db.insert(uavs).values(uav);
    return uav;
  }
  async findById(id: string): Promise<UAV | null> {
    const result = await db.select().from(uavs).where(eq(uavs.id, id));
    return result[0] ?? null;
  }
}
```

### Step 4 — 实现 Service

```typescript
// src/modules/uav/uav.service.ts
import { Injectable } from '@nestjs/common';
import { PythonBackendClient } from '@/clients';
import { UavRepository } from './repositories/uav.repo';

@Injectable()
export class UavService {
  constructor(
    private readonly repo: UavRepository,
    private readonly pythonClient: PythonBackendClient,
  ) {}

  async createUav(data: CreateUavInput): Promise<UAV> {
    const uav: UAV = { ...data, status: UAVStatus.IDLE };
    return this.repo.save(uav);
  }
}
```

### Step 5 — 编写 Controller

```typescript
// src/modules/uav/uav.controller.ts
import { Controller, Post, Body } from '@nestjs/common';
import { ZodValidationPipe } from '@/shared';
import { UavService } from './uav.service';
import { CreateUavDto } from './dto/create-uav.dto';

@Controller('uavs')
export class UavController {
  constructor(private readonly uavService: UavService) {}

  @Post()
  async create(@Body(new ZodValidationPipe(CreateUavDto)) body: CreateUavInput) {
    return this.uavService.createUav(body);
  }
}
```

### Step 6 — 注册 Module

```typescript
// src/modules/uav/uav.module.ts
@Module({
  controllers: [UavController],
  providers: [UavService, UavRepository],
  exports: [UavService],
})
export class UavModule {}

// src/app/app.module.ts — 加入 imports
@Module({
  imports: [CommonModule, AgentModule, UavModule],
})
export class AppModule {}
```

### 涉及文件

| 步骤 | 文件 | 动作 |
|------|------|------|
| 1 | `packages/shared-ts/src/domain/models.ts` | 修改 — 添加接口 |
| 2 | `modules/uav/dto/create-uav.dto.ts` | 新增 — Zod 校验 |
| 3 | `modules/uav/repositories/uav.repo.ts` | 新增 — 数据访问 |
| 4 | `modules/uav/uav.service.ts` | 新增 — 业务逻辑 |
| 5 | `modules/uav/uav.controller.ts` | 新增 — 路由 |
| 6 | `modules/uav/uav.module.ts` | 新增 — 模块注册 |
| 7 | `app/app.module.ts` | 修改 — 导入新模块 |

---

## 共享类型

通过 `@st-risk/shared-ts` 包实现前后端类型共享：

```mermaid
graph LR
    subgraph shared-ts
        E[enums/] --- D[domain/]
        D --- A[api/]
        A --- U[utils/]
    end

    FE[前端] -->|import| shared-ts
    NODE[Node 后端] -->|import| shared-ts
    PY[Python 后端] -.->|对应| D
```

```typescript
import { UAV, UAVStatus, Task, TaskPriority } from '@st-risk/shared-ts';
```

## 环境变量

| 变量 | 默认值 | 说明 |
|------|--------|------|
| `PORT` | `3000` | 服务端口 |
| `NODE_API_PORT` | `3000` | 备选端口变量 |
| `PYTHON_BACKEND_URL` | `http://localhost:8000` | Python 后端地址 |
| `DATABASE_URL` | `postgresql://postgres:postgres@localhost:5432/st_risk` | PostgreSQL 连接 |

## 依赖

### 运行时

- @nestjs/common, @nestjs/core, @nestjs/platform-express
- @st-risk/shared-ts（workspace 内部包）
- drizzle-orm + postgres
- zod, rxjs, reflect-metadata

### 开发

- @nestjs/cli, @nestjs/testing
- drizzle-kit
- jest, ts-jest
- eslint, @eslint/js, typescript-eslint
- typescript

## 空域规划接口

`airspace` 模块负责 **DB → Node → Python** 这条链路：Node 直接从 PostGIS 读空域模型
与障碍圆，组装成 Python `/paths/plan` 的报文，再把返回的局部米制航点批量回填经纬度。
投影换算全在 SQL 里做（`ST_Transform`），Node 侧不引 proj 库。

> 分工：**空域建模结果只存在库里**。Node 这组接口是给前端展示与规划用的；
> Python 端没有 `/airspace/*` 路由（它只通过 `/paths/plan` 的 `model_id` 读同一批表）。

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/airspace/models` | 列出空域模型（读 `airspace_models`） |
| GET | `/airspace/models/:id` | 模型详情 |
| GET | `/airspace/models/:id/clearance?lon=&lat=` | 单点净空（调库函数 `airspace_clearance_m`） |
| POST | `/airspace/plan` | 用空域模型规划，返回带经纬度的航点 |
| POST | `/airspace/plan-route` | 单机多点巡飞：起点 → 依次多个停靠点 →（可选）返航，返回分段 legs |

### POST /airspace/plan

```json
{
  "modelId": "lhasa_osm_v2",
  "uavId": "uav-01",
  "taskId": "task-001",
  "start": { "lon": 91.1150, "lat": 29.6535, "alt": 8 },
  "goal":  { "lon": 91.1370, "lat": 29.6480, "alt": 8 },
  "flightAltitude": 8,
  "gridResolution": 3,
  "searchMargin": 150,
  "radiusScale": 1.2
}
```

`flightAltitude` 是高度切片：只有 `height_m >= flightAltitude` 的建筑算障碍，低于它的
被飞越。返回体里 `obstacleCount` 是建筑栋数、`circleCount` 是障碍圆个数，航点带
`x/y/z`（局部米制 + 巡航高度）与 `lon/lat`。

### POST /airspace/plan-route

「一架无人机依次飞 A、B、C 再回来」只能走这里 —— 分配器（`/tasks/allocate`）是
**一机一个任务**，多个点会被 CW/匈牙利拆给多架机。

```json
{
  "modelId": "lhasa_osm_v2",
  "uavId": "uav-lh-01",
  "taskId": "tour-001",
  "start":  { "lon": 91.11405, "lat": 29.65720, "alt": 80 },
  "stops": [
    { "lon": 91.13175, "lat": 29.65290, "alt": 80 },
    { "lon": 91.13135, "lat": 29.65169, "alt": 80 },
    { "lon": 91.11736, "lat": 29.65795, "alt": 80 }
  ],
  "returnToStart": true,
  "flightAltitude": 80,
  "searchMargin": 150,
  "algorithm": "astar",
  "speed": 12
}
```

返回 `legs[]`（`kind: "go" | "return"`，每段自带航点 / 距离 / 耗时）、`stops[]`、
合并后的 `waypoints[]` 与 `totalDistance / estimatedTime / waypointCount`。
实现上每段都复用 `/airspace/plan` 的同一套障碍圆与算法参数，段与段之间首尾相接；
与起点重合（< 1 m）的停靠点会被跳过（Python 拒绝零长度航段）。

### 四个实现细节

1. **读障碍用 `airspace_obstacle_circles`，不是 `airspace_obstacles`**。一栋狭长建筑
   用一个等面积圆覆盖不住，入库时已按足迹拆成保守圆；直接拿单圆出航线会擦到建筑角部。
2. **`postgres` 是 CJS 包**，`import postgres from 'postgres'` 在
   `allowSyntheticDefaultImports` 下能过类型检查，但运行时拿到 `undefined` —— 必须写
   `import postgres = require('postgres')`。
3. **`PythonBackendClient` 由 `@Global()` 的 `ClientsModule` 用工厂注入**。构造函数参数
   是 TS interface（编译成 `Object`），直接 provide 类会让 Nest 试图注入 `Object` 而
   启动失败。
4. **`.env` 由 `src/config/load-env.ts` 在启动最前面加载**（零依赖，向上找
   `.env`；已存在的环境变量优先）。`db/engine` 在模块加载时就读 `DATABASE_URL`，
   放晚了会拿到默认值。

联调自测：起好 Python、本服务后跑

```bash
cd ../python-fastapi-backend && python scripts/e2e_airspace_plan.py
```

## 自然语言解析接口

`nl-intent` 负责 **中文指令 → Python `/tasks/allocate` 报文**。职责切得很硬：

| 环节 | 谁做 | 产出 |
|---|---|---|
| 理解 | LLM（pi-ai 工具调用 `emit_plan`） | scenario 描述符 + 任务列表 + 字段证据 |
| 落坐标 | `PoiRepo`（查 `pois` 表） | 地名 → WGS84 + 局部米制 x/y；查不到直接 422 |
| 拼装 | `NlIntentService` | 读库取 uavs/stations、推算法、任务写回 `tasks` 表、诊断告警 |
| 求解 | Python `POST /tasks/allocate` | 分配结果（可选，`execute: true` 才调） |

**LLM 不拼报文**。这样换后端契约只改 service，不用重新调 prompt —— prompt 只约束
「哪些话对应哪个字段」，与服务间协议解耦。

| 方法 | 路径 | 说明 |
|------|------|------|
| POST | `/nl/parse` | 自然语言 → 结构化报文（可代调 Python） |
| GET | `/nl/health` | 当前 provider/model 与 key 是否就位 |

### POST /nl/parse

```json
{
  "instruction": "一架无人机依次去大昭寺、色拉寺、罗布林卡巡检，色拉寺最急",
  "execute": true
}
```

坐标不用传 —— 指令里的地名就是坐标来源。`locations` 是**用户确认过的任务点**：
前端弹出「补充任务点」对话框后，用户在地图上点了位或手填经纬度，会连高度一起回传，
按下标对应 `tasks`，并**优先于**地名库与模型给的坐标：

```json
{
  "instruction": "派一架无人机依次去东边那三个点巡检",
  "locations": [
    { "x": 300, "y": -200, "z": 60, "name": "点位A" },
    { "x": 600, "y": -150, "z": 55, "name": "点位B" }
  ]
}
```

- `z` 是该任务点的高度（米，AGL），会写进 `tasks[i].position.z`；
- `name` 优先于模型归纳的任务名（用户在弹框里改过就以他填的为准）；
- `locations` 比模型识别出的任务多时，多出来的点会直接补成任务（「三个点」这种没名没坐标的话全靠它）。

地名查不到又没给 `locations[i]` 时，返回 **422 `未识别到真实地名`**，并把**整张任务点清单**
（含已落地的点）一起带回去，前端据此弹框逐点补位置/高度（见下文）。

返回：

```json
{
  "instruction": "...",
  "model": "deepseek/deepseek-flash",
  "scenario": { "access_mode": "multi", "return_mode": null, "...": "..." },
  "tasks": [{ "id": "nl-4e8de97b3c96", "name": "色拉寺巡检", "place": "色拉寺",
              "poi": { "name": "色拉寺", "lon": 91.1331, "lat": 29.6975,
                       "x": 386.2, "y": 5262.2, "match": "exact" },
              "position": {"x":386.2,"y":5262.2,"z":0},
              "priority": "urgent", "positionSource": "poi", "coordinateMissing": false }],
  "request": { "uavs": [], "tasks": [], "stations": [], "algorithm": "cw",
               "params": null, "energy_strategy": "none" },
  "fields": { "access_mode": { "value": "multi", "evidence": ["3个点"] } },
  "unsupported": false,
  "unsupportedReason": null,
  "warnings": [],
  "altitude": 80,
  "allocation": { "allocations": [], "unassigned_tasks": [], "algorithm_used": "cw" }
}
```

`request` 就是 **可直接 POST 给 Python `/api/v1/tasks/allocate` 的报文**（字段名
snake_case，与 `AllocateRequest` 一一对应）。`allocation` 只在 `execute: true` 时出现。

另有几个给调度用的判定字段：

| 字段 | 含义 |
|---|---|
| `uavCount` | 原文里的机数（「一架」→ 1，没说 → null） |
| `fleetSize` | 本次**实际派出**的机数：`request.uavs` 已按它裁剪，点 2 架就不会塞 4 架 |
| `crafts` | 用户点名「哪架飞哪些点」时的精确指派（见下），按架号升序 |
| `preciseAssignment` | `crafts` 覆盖了全部任务，可以直接按锁定结果执行 |
| `singleCraftTour` | 只派 1 架且识别到 ≥2 个任务点：**一架机依次飞完**，不要调分配器 |
| `returnHome` | 巡回末尾是否补返航段（原文说「不用回来」时为 false） |
| `degraded` | LLM 没吐 `emit_plan`、本次用 POI 词典规则兜底解析 |
| `altitude` | 原文里识别到的飞行高度（米）。**null = 没说**，前端据此弹框问高度 |

#### 机数与架次（`uav_count` / `craft`）

LLM 除了识别场景，还要填两样东西：

- `uav_count`：用户**点名的总机数**（「派两架」→ 2）。没说就 null，不按任务个数猜。
- 每个任务的 `craft`：这个点由第几架去（1 起）。「一架依次去 A、B、C，另一架去 D」
  → A/B/C 都是 1，D 是 2；「第一架/1号机」直接指定；用户没说谁去哪就全部省略。

service 层据此做两件事：

1. **裁机队**：`request.uavs` 只保留 `fleetSize` 架，挑法一律**就近**：
   - 有分组：把「第几架」整体做一次最小代价指派（总距离最小，不是逐架贪心抢最近）；
     同距先比电量、再比编号，结果可复现。
   - 没分组：贪心覆盖——每轮挑「能让剩余任务点最近距离和降得最多」的那架，
     相当于 k-median 贪心，主城区的点会分给各自最近的机，不会全挤到离重心最近的那架。
   - 坐标缺失的任务点（位置是 `(0,0)` 占位）**不参与**挑机锚点，否则会把机队拽向原点。

   机队列表接口（`/uavs`）仍按 id 排序，界面展示顺序不受影响。
2. **锁指派**：每个点都带 `craft` 时生成 `crafts`，把架号映射到具体 `uavId`，
   并给出 `estimated_cost`（欧氏距离 × 优先级权重，与 Python 分配器同口径）。
   这时前端**不调 `/tasks/allocate`**，避免 CW/匈牙利把用户的分组重新分车。

```json
{
  "uavCount": 2,
  "fleetSize": 2,
  "preciseAssignment": true,
  "crafts": [
    { "index": 1, "uavId": "uav-03", "mode": "tour", "returnHome": true,
      "tasks": [{ "id": "nl-a1", "name": "大昭寺巡航", "place": "大昭寺",
                  "position": {"x":175,"y":319,"z":0}, "cost": 91.2 },
                { "id": "nl-b2", "name": "八廓街巡航", "place": "八廓街", "...": "..." },
                { "id": "nl-c3", "name": "罗布林卡巡航", "place": "罗布林卡", "...": "..." }] },
    { "index": 2, "uavId": "uav-01", "mode": "single", "returnHome": true,
      "tasks": [{ "id": "nl-d4", "name": "仙足岛巡航", "place": "仙足岛", "...": "..." }] }
  ]
}
```

`request.uavs` 同步只含 `uav-03`、`uav-01`。`craft` 缺失时用「第 N 架 / N 号机 /
另一架 / 剩下的」按地名在原文里的位置规则兜底分组（`craft-plan.ts`）。

前端据此分两路：`crafts` 里有 `mode: "tour"` 的架 → 每架调一次
`/airspace/plan-route` 生成自己的航线；全是 `single` → 直接按 `crafts` 记分配结果
（`algorithm_used: "locked"`），都不再让分配器换机。

`singleCraftTour: true` 时前端不调 `/tasks/allocate`（会拆成多架），改调
`/airspace/plan-route` 并把 `returnToStart` 设成 `returnHome`。

### 算法推导

LLM 只判断「是不是一架飞多点、机型是否异构」，算法由 service 决定：

| 场景 | 算法 |
|------|------|
| `heterogeneous: true`（机型/载重不一） | `de`（带 `pop_size/generations`） |
| `access_mode: "multi"`（一机多点巡回） | `cw`（Clarke-Wright） |
| 其余（一对一派遣） | `hungarian` |

`algorithm` 字段可强制覆盖，此时 `warnings` 里会写明「按场景推导本应是 X」。

### 地名 → 坐标（`pois` 表）

自然语言里没有坐标，只有地名。**LLM 被明令禁止编坐标**（prompt 里写了「即使你知道
拉萨经纬度也不要填」），它只输出 `place_name`；坐标由 `PoiRepo` 查 `pois` 表得到：

| 档 | 规则 | 例子 |
|---|---|---|
| exact | `name_norm` 全等 | 「色拉寺」→ 色拉寺 |
| alias | 命中 `aliases`（alt_name / name:zh / 括号前核心名） | 「布达拉宫」→ 布达拉宫 |
| fuzzy | 双向包含 | 「大昭」→ 大昭寺；「八廓街」→ 八廓街道 |

都查不到就整单 422，不给半个方案，并把**全部任务点**带回去（已落地的点也在里面，
前端按下标回传 `locations` 才不会错位）：

```json
{ "message": "未识别到真实地名",
  "unrecognized": ["仓库巡检"],
  "suggestions": [{ "index": 1, "place": "仓库巡检",
                    "suggestions": ["置信仓库", "农资仓库"] }],
  "tasks": [
    { "index": 0, "name": "大昭寺巡检", "place": "大昭寺", "lon": 91.1318, "lat": 29.6529,
      "x": 175.0, "y": 319.2, "z": 0, "suggestions": [], "resolved": true },
    { "index": 1, "name": "仓库巡检", "place": null, "lon": null, "lat": null,
      "x": 0, "y": 0, "z": 0, "suggestions": ["置信仓库"], "resolved": false }
  ] }
```

`resolved: false` 的点就是前端弹框里需要用户点图/填经纬度的那几行；
`lon/lat` 为空时前端用 `x/y`（局部米制）自行换算。

为什么不做 (0,0) 兜底：多个任务会挤在原点、分配代价恒为 0，看起来"成功了"其实全是假数据。

### 任务写回 `tasks` 表

解析成功的任务会 upsert 进 `tasks`（`id` 由「地名 + 坐标」哈希成 `nl-xxxx`）：
- 换措辞（「大昭寺巡检」/「大昭寺看看」）落同一行，不越攒越多；
- `allocation_items.task_id` 从此指向真实记录，不再悬空；
- 前端与 ④ 任务分配查的是同一批任务。

落库失败只加一条 warning，不影响本次返回。

### 会告警但不阻断的情况

- 指令说「2 架」但库里 idle 只有 1 架 → 按实际 1 架派并告警
- 指令说「2 架」而库里 idle 有 4 架 → 只派 2 架，其余不参与（`request.uavs` 已裁）
- 用户点名了分组但分组里出现第 N 架 > 点名机数 → 按分组架数派并告警
- 架号分组没能覆盖全部任务 → 不生成 `crafts`，退回分配器分车（任务不会凭空消失）
- 指令说「一架」却有多个任务点 → 标记 `singleCraftTour`，不再按 10 架分车
- LLM 两次都没吐 `emit_plan`（deepseek-flash 偶发空回复）→ 用 `pois` 词典按出现顺序
  抠地名 + 关键词判机数/返航，返回 `degraded: true` 并告警，不让整句话直接报错
- 提到充电但 `charging_stations` 表不存在/为空
- `time_budget_ms`、`return_mode` 是统筹求解（Python `POST /paths/solve`）的维度，`/tasks/allocate` 不消费 → 明说已忽略
- 识别到 0 个任务（闲聊）→ 空报文 + 告警，而不是假装成功
- 地名没命中但调用方传了 `locations[i]` → 用注入坐标（含高度/名字），坐标来源记为 `caller`
- `tasks` 表写入失败 → 本次结果照常返回，附加「任务只在响应里，未落库」

### 配置

```bash
NL_AGENT_PROVIDER=deepseek          # 换 openai/anthropic/openrouter 同理
NL_AGENT_MODEL=deepseek-flash
NL_AGENT_TIMEOUT_MS=15000
DEEPSEEK_API_KEY=sk-...             # 或 NL_AGENT_API_KEY / OPENAI_API_KEY
```

`pi-ai` 是 **ESM-only**，而本工程编译成 CommonJS，`tsc` 会把 `await import()` 降级成
`require()` 从而抛 `ERR_PACKAGE_PATH_NOT_EXPORTED`。`llm/esm.ts` 用 `new Function`
取回原生动态 import 绕开降级 —— 别改成普通 `import()`。

联调自测（两个服务都起好）：

```bash
cd ../python-fastapi-backend
python scripts/e2e_nl_allocate.py          # 4 条用例 / 26 项断言，约 10 秒
python scripts/e2e_nl_allocate.py --skip-llm   # 只查端点，不烧 token
```
