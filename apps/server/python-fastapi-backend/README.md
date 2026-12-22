# ST-Risk UAV — Python FastAPI Backend

算法服务，负责路径规划、任务分配、风险评估等核心计算。

## 技术栈

| 项 | 技术 |
|---|------|
| 语言 | Python ≥ 3.12 |
| 框架 | FastAPI + Uvicorn |
| 数据校验 | Pydantic ≥ 2.0 |
| ORM | SQLAlchemy 2.0（异步）+ Alembic |
| 数据库 | PostgreSQL + PostGIS + pgvector |
| 测试 | pytest + httpx |
| 包管理 | uv |

## 快速开始

以下命令均在 `apps/server/python-fastapi-backend/` 目录下执行（`src.main` 使用绝对导入 `from src...`，在别的目录启动会 `ModuleNotFoundError`）。

**统一用项目 uv 环境**：所有 Python 命令写成 `uv run --no-sync python ...`（`--no-sync` 直接复用已装好的 `.venv`；不加会按 `uv.lock` 去 GitHub 拉 wheel，受限网络会失败）。**不要用 conda 或裸 `python`** —— 裸 `python` 会落到系统解释器，缺 `path_planning1` / `scene_io` / `geopandas` 等依赖。

激活 venv 后（Windows: `.venv\Scripts\activate`；POSIX: `source .venv/bin/activate`）可直接用 `uvicorn` / `pytest` / `ruff` / `alembic`；未激活时换成 `uv run --no-sync python -m ...`。

```bash
# 建虚拟环境（uv 0.12.x 下 uv sync 不可用，见下）
uv venv

# 安装运行时 + 开发依赖（含 pytest-asyncio），-e 可编辑安装
.venv/Scripts/python.exe -m pip install -e ".[dev]"
# 或（uv 直接装进当前 venv）：
uv pip install -e ".[dev]"
# 不要用 uv sync：uv.lock 未入库，且 [project.scripts] 的入口点不会被安装

# 启动服务（开发模式，reload）
uvicorn src.main:app --reload --host 0.0.0.0 --port 8000
# 或在 monorepo 根目录
pnpm run dev:py

# 测试
pytest tests/ -q

# Lint & 格式化
ruff check src/
ruff format src/
```

数据库迁移见下方「数据库」一节。服务启动后访问 http://localhost:8000/docs 查看 Swagger 文档。

## 数据目录与全流程（拉萨）

`data/` 按 `docs/数据准备与处理.md` 的规范组织，世界与任务包分开；拉萨城关区
（13.1 × 11.6 km，10869 栋建筑 + ASTER DEM）已经建好，说明见
[`data/README.md`](data/README.md)。

```bash
# 世界（region / building / dem / world.json）——被 gitignore，用脚本重建
uv run --no-sync python -c "import scene_io; print(scene_io.load_world('data/worlds/lhasa_chengguan').frame_hash)"

# 全流程：自然语言 → 任务分配 → 航线规划（需 Node 3000 + 本服务 8000）
uv run --no-sync python scripts/run_lhasa_pipeline.py
uv run --no-sync python scripts/run_lhasa_pipeline.py --instruction "派两架无人机去大昭寺和八廓街巡检" --algorithm de
```

流水线各步与产物：`nl/parse`（Node）→ pois 地名匹配 → `data/missions/<id>/`（`scene_io.load_mission`
校验）→ `/tasks/allocate`（自研算法）→ `path_planning1` 逐段规划（真实建筑 + DEM）→
`data/results/<id>/run.json`。三条坐标口径（经纬度 / world ENU / 系统 ENU）的差别见数据目录说明，
**不要混用**。

`pois` 没命中的地名会走百度地理编码兜底（`BAIDU_MAP_AK` 或 `BAIDU_MAP_AUTH_TOKEN`），
坐标纠偏成 WGS84，并用 `confidence`/`level`/运营区包络过滤伪命中；关掉用 `--no-geocode`，
细节见 [`data/README.md`](data/README.md)。

**手动跑全流程的分步操作（含三个进程、验证命令、排错表）见
[`docs/run-full-pipeline.md`](docs/run-full-pipeline.md)。**

## 架构

### 分层总览

```mermaid
graph TB
    subgraph 表现层
        R[api/v1/endpoints/]
    end
    subgraph 契约层
        S[schemas/]
    end
    subgraph 业务层
        SV[services/]
    end
    subgraph 领域层
        D[domain/]
    end
    subgraph 算法层
        A[algorithms/]
    end
    subgraph 数据访问层
        RE[repositories/]
    end
    subgraph 数据库层
        DB[db/ + db/models/]
    end
    subgraph 基础设施
        U[utils/]
    end

    R -->|调用| SV
    R -.->|使用| S
    SV -->|调用| A
    SV -->|使用| D
    RE -->|查询| DB
    SV -->|通过| RE
    A -->|使用| D
    RE -->|使用| D
    SV -->|使用| U
```

### 三层模型

```mermaid
graph LR
    A[API 模型<br>schemas/] -->|转换| B[领域模型<br>domain/]
    B -->|映射| C[ORM 模型<br>db/models/]
    D[repositories/] -->|桥接| B
    D -->|桥接| C
```

- **API 模型** (`schemas/`)：请求/响应 DTO，仅用于路由层
- **领域模型** (`domain/`)：业务实体，用于 services/algorithms
- **ORM 模型** (`db/models/`)：数据库表结构，SQLAlchemy 映射

### 目录结构

```
src/
├── main.py                            # 入口（lifespan 优雅启动/退出）
├── __init__.py
│
├── api/                               # 表现层
│   └── v1/
│       ├── api.py                     #   路由汇总注册
│       └── endpoints/
│           ├── common.py              #   GET /health, GET /algorithms
│           ├── deps.py                #   公共依赖注入
│           ├── uav_resource.py        #   ① 无人机资源管理
│           ├── task_adaptability.py   #   ② 任务适配评估
│           ├── risk_assessment.py     #   ③ 飞行风险评估
│           ├── task_allocation.py     #   ④ 任务分配
│           ├── route_planning.py      #   ⑤ 航线规划 + 统筹求解（POST /paths/solve）
│           └── flight_monitoring.py   #   ⑥ 飞行监控
│
├── schemas/                           # API 契约层
│   ├── uav_resource.py
│   ├── task_adaptability.py
│   ├── risk_assessment.py
│   ├── task_allocation.py
│   ├── strategy.py                    #   统筹求解契约（ScenarioDescriptor / SolveRequest / SolveResponse）
│   ├── route_planning.py
│   └── flight_monitoring.py
│
├── services/                          # 业务层
│   ├── uav_resource/service.py
│   ├── task_adaptability/service.py
│   ├── risk_assessment/service.py
│   ├── task_allocation/service.py
│   ├── strategy/                      #   统筹求解：router（归一化+选型）/ pipeline（执行）
│   ├── airspace/                      #   空域模型：库行 ↔ 障碍物（内部模块，无对外 API）
│   ├── route_planning/service.py
│   └── flight_monitoring/service.py
│
├── domain/                            # 领域层
│   ├── models.py                      #   实体
│   ├── enums.py                       #   枚举
│   └── exceptions.py                  #   异常
│
├── algorithms/                        # 算法层（可插拔注册表）
│   ├── registry.py                    #   统一注册表
│   ├── path_planning/
│   │   ├── pp1_adapter.py             #   path_planning1 适配层（RRT + NLP 轨迹优化）
│   │   └── clearance.py               #   航段净空复核（圆形障碍）
│   └── task_allocation/
│       ├── hungarian.py               #   匈牙利算法
│       ├── auction.py                 #   拍卖算法
│       ├── clarke_wright/             #   CW 构造启发式（可挂能量层）
│       ├── differential_evolution/    #   DE 优化（可挂能量层）
│       └── energy/                    #   内层补给：可行性检查 / 贪心插站 / DP 最优
│
├── repositories/                      # 数据访问层
│   ├── base.py                        #   基础仓储
│   ├── uav_repo.py
│   ├── adaptability_repo.py
│   ├── flight_log_repo.py
│   └── risk_repo.py
│
├── db/                                # 数据库层
│   ├── engine.py                      #   SQLAlchemy 引擎
│   ├── base.py                        #   Base 声明
│   └── models/
│       ├── uav.py
│       ├── task.py
│       ├── flight_log.py
│       ├── allocation.py
│       └── risk_record.py
│
└── utils/                             # 工具层
    ├── config.py                      #   Settings（pydantic-settings）
    └── utils.py
```

### 各层职责

| 层 | 目录 | 职责 |
|---|------|------|
| 表现层 | `api/v1/endpoints/` | 路由处理器，HTTP 校验与响应格式化 |
| 契约层 | `schemas/` | API 请求/响应 Pydantic 模型 |
| 业务层 | `services/` | 业务编排，调用算法与仓储 |
| 领域层 | `domain/` | 实体、枚举、异常，零业务逻辑 |
| 算法层 | `algorithms/` | 纯算法实现，通过 registry 统一注册 |
| 数据访问层 | `repositories/` | 封装数据库 CRUD |
| 数据库层 | `db/` | 引擎、会话、ORM 模型 |
| 工具层 | `utils/` | 配置管理、通用工具函数 |

## API 端点

> 任务分配模块的完整接口文档（字段表、实测示例、算法参数、代价语义、已知限制）见
> **[docs/api/task-allocation.md](docs/api/task-allocation.md)**。下表仅为端点速查。

### 公共

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | `/health` | 健康检查 |
| GET | `/algorithms` | 列出所有已注册算法 |

### ① 无人机资源管理 (`/uavs`)

| 方法 | 路径 | 说明 |
|------|------|------|
| POST | `/uavs` | 注册无人机 |
| GET | `/uavs` | 获取无人机列表 |
| GET | `/uavs/{id}` | 获取单个无人机 |
| GET | `/uavs/{id}/snapshot` | 单机健康快照 |
| PATCH | `/uavs/{id}/status` | 更新无人机状态 |
| DELETE | `/uavs/{id}` | 注销无人机 |

### ② 任务适配评估 (`/adaptability`)

| 方法 | 路径 | 说明 |
|------|------|------|
| POST | `/adaptability/evaluate` | 单架 UAV 适配评估 |
| POST | `/adaptability/batch` | 批量适配评估 |

### ③ 飞行风险评估 (`/risk`)

| 方法 | 路径 | 说明 |
|------|------|------|
| POST | `/risk/assess` | UAV-Task 组合风险评估 |

### ④ 任务分配 (`/tasks`)

| 方法 | 路径 | 说明 |
|------|------|------|
| POST | `/tasks/allocate` | 任务分配（支持多算法：hungarian / auction / cw / de，含充电站补给计划） |
| GET | `/tasks/algorithms` | 列出可用的任务分配算法及其参数 |
| GET | `/tasks/runs` | 历史分配运行列表（需 `UAV_REPOSITORY_BACKEND=db`） |
| GET | `/tasks/runs/{run_id}` | 单次分配运行明细 |

### ⑤ 航线规划 (`/paths`) — 含统筹求解

| 方法 | 路径 | 说明 |
|------|------|------|
| POST | `/paths/plan` | 航线规划（带 `model_id` 时读库里的空域模型取障碍，否则用传入的 `obstacles`） |
| GET | `/paths/algorithms` | 列出可用路径规划算法 |
| POST | `/paths/solve` | 统筹求解：按 `scenario` 自动选算法、执行、回补给计划与选型报告 |

统筹求解不再单独占栏目，归在本栏。`/paths/solve` 与 `/tasks/allocate` 吃同一套
`uavs / tasks / stations` 形状：`/nl/parse` 解析出的 `request` 打到
`/tasks/allocate` 就是「按指定算法分配」，打到 `/paths/solve` 则多一层自动选型
（`strategy_report` 会说明走了哪条规则）。契约详见
[与 Node 后端对接](#与-node-后端对接)。

#### 规划引擎：`path_planning1`（`pp1`）

算法已换成外部库 `uav-path-planning1`（wheel 依赖写在 `pyproject.toml`）：
**RRT 初始化 + 连续轨迹优化（最短飞行时间）**，带净空与真高带约束。
`src/algorithms/path_planning/pp1_adapter.py` 只做翻译，不改算法：

| 本服务的入参 | 库的世界模型 |
|---|---|
| `bounds` / 起终点包络 | `region.geojson`（库的 ENU 原点是这个 bbox 左下角） |
| 每个 `Obstacle`（圆心 + 半径 + 顶高 `center.z`） | 外接 12 边形建筑，`Height` 取顶高：航线可从矮楼顶上越过；没带顶高（`z<=0`）时写 500 m ⇒ 只能绕飞（>64 个圆时按顶高分档求并集） |
| 请求的 `z` | 库的**绝对高程**（`with_dem=false` ⇒ 地面 0 ⇒ 绝对 z 即真高） |
| `algorithm` | `pp1` 为规范名；`astar` / `rrt` 保留为**兼容别名**，执行体都是库引擎 |

口径按库的 v0.4.0 使用说明对齐（改接口前先看这几条）：

- **z 只有一种，绝对高程**：`z > 0` 原样传给库；落在真高带 `[agl_min_m, agl_max_m]`（默认
  10–120 m）外就返回 `400 out_of_flight_band`，**不静默抬高**。`z <= 0` 表示调用方没指定高度，
  按 30 m 真高补（本服务 `Position.z` 默认 0，Node 传来的也常是 0）。
- **终点另有判定**（起终点口径不同，别混）：终点落在建筑内 ⇒ 抬到**楼顶 + 10 m**
  （显式给了更高高度就保留，给了更低也抬上来，否则必然 `start_or_goal_blocked`）；
  终点在空地 ⇒ 自动高度取**周边 8 m 内最高楼 + 10 m**（至少 10 m）。空地不能死给 10 m：
  老城街面两侧十几米的楼会让 10 m 高度净空不足（`start_or_goal_blocked`），实测八廓街要 27 m。
  直连传 `obstacles`（无库）时只退化成 10 m 兜底。楼顶 + 10 m 不夹飞行带——楼高超上限
  就该报 `out_of_flight_band`，压回去等于藏问题。
- **障碍高度切片按航线最低点**：切片的 `min_height` 取 `min(起点 z, 终点 z, flight_altitude) - 5 m`，
  不是 `flight_altitude`。终点要下降到楼顶/地面时，低于巡航高度的楼同样是障碍；
  只按巡航高度切会把它们全滤掉，规划器看不见楼就直飞，最后一段直接穿楼。
- **回执分三态**：正常（有 `trajectory`）/ 降级（`degraded=true`，只有几何折线，时长不可信）/
  不可行（HTTP 4xx/5xx + `failure_code`）。降级是 `200`，别当成失败。
- **距离与时长以库为准**：`plan.total_distance = metrics.length_m`、
  `plan.estimated_time = metrics.duration_s`，不再拿 `length/speed` 重算
  （文档明确短航段的爬升会被低估）。`metrics` 里还有 `min_clearance_m` / `params_hash` /
  `dataset_digest` / `warnings`。
- **失败码 → HTTP**：端点类（`out_of_flight_band` / `start_or_goal_blocked` /
  `endpoint_in_nofly` / `outside_world` / `od_too_long`）→ **400**（改点就能解决）；
  走廊类（`rrt_no_path` / `roi_no_path`）→ **422**（几何上确实无解）；
  `path_clearance_violated` → **500**（求解器缺陷，别重试，带 OD + `params_hash` 上报）。
- **参数**：`params` 既认库的原生键（`roi.*` / `spacing_m` / `agl_*` / `seed` /
  `vehicle.*` / `planner.*`，可嵌套），也认旧名 `grid_resolution`、`search_margin`、
  `max_iterations`、`step_size`；**拼错直接 400**，库的报错会列出可用键。
  顶层 `grid_resolution` 不传就用库默认 `[4, 4, 2] m`（传 1.0 会慢一个数量级）。
- **走廊半宽**：调用方给了 `roi.half_width_m` 或 `roi.width_ratio` 就听它；都没给才按
  "离基线最远的障碍 + 余量"自动算，绕行空间不够时 `roi_no_path`。
- **大规模障碍**：`model_id` 模式下 2.4 km 航线实测 7.7 万个圆（一栋楼被拆成 ~8 个圆）。
  障碍数 > 64 时先用 shapely 求并集再写成建筑，把同楼的圆合成一块，避免库装载爆炸；
  2000 圆实测 1.5 s（建世界 + 规划）。并集只取外环，空洞会被填上——保守方向。
- **`ctx` 复用**：库文档要求"`ctx` 建一次、`plan` 每段一次"。适配层按
  **区域 + 障碍 + 参数**做 8 条 LRU 缓存（`pp1_adapter.cache_info()` 可看命中率），
  同一 `bounds` + 同一障碍集合的连续请求直接复用；参数一改就重建。
- **为什么用 `on_demand`**：本服务的"世界"由每条请求的障碍合成，没有稳定城市数据集可
  预建全域场（文档的生产模式 `startup` 要 120 s 建场 + 1.15 GB 产物）。
- **耗时**：单航段 0.4–3.5 s（不可行时最慢）。端点用 `asyncio.to_thread` 跑，不堵事件循环；
  同一 `ctx` 上加了锁串行求解。Node 侧 10 s 超时够用，但别把它当毫秒级接口。
- **并发**：库建议进程池（求解单核密集）。当前是单进程 + 每 `ctx` 一把锁，够单机联调；
  多机并发压测前应先上进程池或独立 worker。


### ⑥ 飞行监控 (`/monitoring`)

| 方法 | 路径 | 说明 |
|------|------|------|
| POST | `/monitoring/snapshot` | 提交无人机健康快照 |
| GET | `/monitoring/overview` | 监控总览 |
| GET | `/monitoring/track/{uav_id}` | 获取飞行轨迹 |
| GET | `/monitoring/alerts/{uav_id}` | 获取告警列表 |
| DELETE | `/monitoring/alerts/{uav_id}` | 清除告警 |

## 与 Node 后端对接

Node 后端（NestJS，`apps/server/node-backend`）是**接口标准**：它写死的路径与请求形状，
本服务必须原样接受。对接口径的回归测试见 `tests/test_api_node_contract.py`——payload
全部照抄 Node 侧的真实输出，Node 改契约时这张表先红。

### 端点映射（`node-backend/src/clients/python-backend/client.ts`）

| Node 方法 | 实际路径 | 状态 |
|-----------|----------|------|
| `get('/health')`（对齐 Nest 自身健康检查语义） | `GET /api/v1/health` | ✅ `{"status":"ok"}` |
| —（`nl/parse` 的 `request` 同样形状，可手工转发） | `POST /api/v1/paths/solve` | ✅ 并入 ⑤ 航线规划 |
| `allocateTasks(params)` | `POST /api/v1/tasks/allocate` | ✅ |
| `planPath(params)` | `POST /api/v1/paths/plan` | ✅ |
| `assessRisk(params)` | `POST /api/v1/risk/assess` | ✅ |
| `evaluateAdaptability(params)` | `POST /api/v1/adaptability/evaluate` | ✅ 支持内联 `uav` |

### `/paths/solve` 契约

```
POST /api/v1/paths/solve
{
  "uavs":     [{ "id", "position": {x,y,z}, "speed", "max_payload", "battery", "status" }],
  "tasks":    [{ "id", "position": {x,y,z}, "priority", "payload_weight", "time_limit" }],
  "stations": [{ "id", "position": {x,y,z}, "power", "slots" }],
  "scenario": { access_mode, return_mode, cooperative, has_dependencies,
                time_windows, priority_mix, heterogeneous, charging, time_budget_ms },
  "params":   null
}
→ 200 { allocations, unassigned_tasks, algorithm_used, recharge_plans, strategy_report }
```

- `scenario` 9 个字段全部可 `null` / 整体可缺省，由 `services/strategy/router.py:normalize()`
  按数据推导（推导出来的字段名回在 `strategy_report.inferred_fields`）。
- 选型规则：R1 一对一指派（hungarian）／R2 多目标（cw→de）／R3 含充电站（cw→de + 能量层）／
  R4 `time_budget_ms < 1000` 降级只跑 cw。
- `cooperative=true`、`has_dependencies=true`、`time_budget_ms<=0` → **400**
  （Node 侧会前置拦截，Python 兜底，避免"只有调用方 400 才知道"）。
- `uavs` / `tasks` 为 `min_length=1`：Node 的空机池（`ResourceRepo` 读库失败时返回 `[]`）
  直接转发过来是 **422**，这是 Node README 里已记录的约定，不要改成"空池返回空解"。
- 落库：`UAV_REPOSITORY_BACKEND=db` 时与 `/tasks/allocate` 同口径写 `allocation_runs` +
  `allocation_items`（`algorithm` 记实际执行的算法，选型过程在 `strategy_report` 里回给调用方）。

### 联调注意

| 项 | 说明 |
|----|------|
| 地址 / 端口 | Node 读 `PYTHON_BACKEND_URL`，默认 `http://localhost:8000`；本服务默认 8000 |
| 超时 | Node `PythonBackendClient` 默认 **10s** 超时；de 的 `generations`/`pop_size` 调大后单次 `/solve` 可能超过 10s → Node 侧报 `The operation was aborted`。要走大种群请同时调大 Node 侧 timeout，或用 `params` 压小规模 / 设 `time_budget_ms` 触发降级 |
| 机型数据归属 | 机型在 **Node 自己的库**里，本服务默认内存后端并不持有它们 → `/adaptability/evaluate` 支持直接内联 `uav`；`/uavs` 注册同时接受 `position{x,y,z}`（Node 形状）与平铺 `x/y/z`（旧形状） |
| 错误体 | 本服务是 FastAPI 的 `{"detail": ...}`，Node 是 `{"message": ...}`；Node 的 client 目前只抛 `Python backend <status>: <statusText>`，会丢掉 detail，排查请直接看 Python 日志 |
| 字段命名 | 一律 snake_case（与 Node `request` 一致）。Node 内部 camelCase 只在其自身 API 上出现，不经由本服务 |
| 编码 | 双方都是 UTF-8；Windows Git Bash 下 `curl -d '中文'` 会按 GBK 发送，是终端问题 |

### 联调自测

两个服务都起来后，跑一遍真机链路（不依赖 pytest / requests）：

```bash
# 终端 1：本服务
uv run uvicorn src.main:app --host 127.0.0.1 --port 8000
# 终端 2：Node 后端
pnpm run dev:node
# 终端 3：Node 产参 → Python 求解 + client 4 条路径
uv run --no-sync python scripts/e2e_node_live.py
```

`scripts/e2e_node_live.py` 覆盖：两侧健康检查 → `nl/parse` 出参原样转发 `/paths/solve`
→ `allocate` / `adaptability` / `risk` / `paths` 四条 client 路径，退出码 0 即全通。

空域链路另有一支自测（需要先建好空域模型，见 [空域模型](#空域模型三维障碍空间)）：

```bash
uv run --no-sync python scripts/e2e_airspace_plan.py                    # 默认 8 m AGL / 3 m 栅格
uv run --no-sync python scripts/e2e_airspace_plan.py --alt 12 --grid 2  # 换个高度切片再跑
```

它跑的是 **DB(PostGIS) → Node(:3000) → Python(:8000)**：Node 从库里取建筑圆覆盖、
组装 payload 调 `/paths/plan`、把航点回填经纬度；随后脚本查 `path_plans` 确认落库，
并用**真实建筑足迹**（不是圆）复核航线是否压到高于飞行高度的建筑、给出最小净空。

自然语言分配链路另有一支：

```bash
uv run --no-sync python scripts/e2e_nl_allocate.py          # 中文指令 → Node /nl/parse → /tasks/allocate
uv run --no-sync python scripts/e2e_nl_allocate.py --skip-llm   # 只查端点存活，不消耗 token
```

它验证 Node 解析出的报文**确实能被本服务 /tasks/allocate 接受**：坐标注入生效、
估计代价非零（否则说明任务都落在原点）、算法推导与 `algorithm_used` 一致。

联调最容易卡住的三处（都已实测踩过）：

| 现象 | 原因 | 处理 |
|------|------|------|
| `nl/parse` 返回 `uavs: []`，转发求解端点（`/tasks/allocate`、`/paths/solve`）得 422 | Node 的 `ResourceRepo` 读 `uavs` 表失败（库没起 / `DATABASE_URL` 口令错）被静默吞成空池，仅服务端日志留一行 `读 uavs 失败` | 对齐 `DATABASE_URL` 与 `UAV_DATABASE_URL` 的主机/口令（两者是不同驱动，但必须指向同一实例同一账号） |
| `/paths/plan` 报 500 `got multiple values for keyword argument 'grid_resolution'` | `params` 与顶层字段同名被 `**` 展开两次 | 已修：`services/route_planning` 合并后让顶层字段优先；回归用例 `test_plan_path_tolerates_duplicate_kwargs_*` |
| 大种群的 `/solve` 在 Node 侧 `The operation was aborted` | Node client 写死 10s | 调大 Node 侧 timeout，或设 `time_budget_ms` 触发 R4 降级 |

## 空域模型（三维障碍空间）

把矢量建筑轮廓 + 高度变成规划器可消费的障碍空间，落在 `st_risk` 的四张表里。

> **没有对应的对外 HTTP 接口。** 空域建模结果只做两件事：
> ① 本服务运算 —— `POST /paths/plan` 带 `model_id` 时自己从库里取障碍圆；
> ② 前端展示 —— 由 Node 直读 PostGIS（`node-backend/src/modules/airspace`）出图。
> Python 侧不要新增 `/airspace/*` 端点，这不是 6 大业务模块之一。

| 表 | 内容 | 谁来写 |
|----|------|--------|
| `airspace_models` | 模型元数据：EPSG、局部原点、范围、统计量、各高度切片障碍数 | 建模脚本 |
| `airspace_obstacles` | 逐栋建筑：足迹（4326 + UTM46N）、顶高、等面积半径 | 建模脚本 |
| `airspace_cells` | 25 m 规则格网高度场（最大顶高 + 建筑覆盖率） | 建模脚本 |
| `airspace_obstacle_circles` | **规划用保守圆覆盖**：每栋建筑拆成若干圆，圆的并集包含整块足迹 | 建模脚本 |

### 建模与入库

```bash
uv run --no-sync python scripts/build_airspace_lhasa.py   --geojson "D:/西藏/输出_v3/geojson/拉萨市_建筑高度v2.geojson"   --model-id lhasa_osm_v2
```

数据源是**纯 OSM 轮廓**（9468 栋，不含高德瓦片补充）。脚本幂等：同一 `model_id`
重跑会级联删除旧数据。当前产物：

| 指标 | 值 |
|------|-----|
| 障碍物 | 9468 栋 / 足迹 5.91 km² |
| 高度 | max 46.7 m，p50 6.0 m，p95 9.0 m（低层为主） |
| 格网高度场 | 29113 格 @ 25 m（平均覆盖率 0.32） |
| 规划圆覆盖 | 77662 个（平均 8.2 圆/栋） |
| 高度切片（≥N m 的障碍数） | 6 m: 8529 / 9 m: 3624 / 12 m: 365 / 15 m: 200 / 20 m: 76 / 30 m: 2 |

### 三个必须知道的设计取舍

1. **局部米制坐标系 EPSG:32646（UTM 46N），原点 91.13E/29.65N**。
   不用 EPSG:3857 —— 29.6°N 处面积放大 1.32 倍，半径会系统性偏大。
2. **一栋建筑 = 多个圆，不是一个大圆**。规划器只认「圆心 + 半径」。最初用等面积
   单圆，实测 2.4 km 航线上有 11 处航段擦过建筑角部（等面积圆覆盖不了狭长建筑）；
   改为按足迹生成的格网圆覆盖后降为 0（仅剩低于飞行高度的建筑被正常飞越）。
   `radius_m` 列保留单圆估算值，但**不要拿它出航线**。
3. **高度基准是地面 0（AGL），没有地形**。`st_risk.dem` 是空表且未装
   `postgis_raster`，所以 `top_m` 不含海拔。坡度敏感的航线需要另接 DEM。

### 规划接口的语义

Python 侧参数是 snake_case（`model_id` / `flight_altitude` / `radius_scale` /
`search_margin`），Node 侧是 camelCase，映射在 Node 的 `airspace.service.ts` 里。

- `flight_altitude` 是**巡航高度**，不是切片阈值：切片取的是 `min(起点 z, 终点 z, flight_altitude) - 5 m`。
  终点要降下来时（楼顶 + 10 / 空地自动高度），低于巡航高度的楼同样是障碍——
  只按 `flight_altitude` 切会把它们全滤掉，规划器看不见楼就直飞，最后一段就穿楼。
- 障碍物按「起终点包络外扩 `search_margin`」裁剪，超出上限直接 400 而不是静默截断。
- 规划由 `pp1` 引擎执行（起点净空不足会直接 400；终点落在建筑内会自动抬到楼顶 + 10 m，
  不必手改坐标）；带 `model_id` 的请求仍会用 `is_path_clear` 沿航段独立复核一遍，
  穿障碍就返回 422 并提示「起终点是否落在建筑内」（复核也是 3D：高过楼顶不算穿楼）。
- `radius_scale`（Node 默认 1.2，Python 默认 1.0）是障碍圆膨胀系数：
  1.0 = 只用足迹覆盖圆（净空 1.6 m），1.2 → 3.7 m，1.4 → 8.5 m 但航程多 24%。
  实测数据见下。

### 实测（拉萨老城 2.4 km 航线，8 m AGL）

| 参数 | 障碍建筑 | 航程 | 相对直线 | 真实最小净空 |
|------|---------|------|---------|------------|
| 单圆等面积（旧） | 528 | 2388 m | +7.9% | **0 m，11 处擦角** |
| 圆覆盖 + `radiusScale=1.0` | 550 | 2457 m | +11.0% | 1.59 m |
| 圆覆盖 + `radiusScale=1.2`（默认） | 550 | 2462 m | +11.2% | 3.71 m |
| 圆覆盖 + `radiusScale=1.4` | 550 | 2745 m | +24.0% | 8.54 m |
| 同上但 `flightAltitude=12` | 73 | 2388 m | +7.9% | 8.24 m |

航线剖面（建筑按是否高于飞行高度分色，红线为规划结果）：
`docs/figures/lhasa_airspace_route.png`

## POI 地名库（自然语言 → 坐标）

自然语言里的「去色拉寺巡检」不能凭空给坐标 —— `pois` 表是全系统唯一的地名→坐标出处。
数据由灌库脚本写入，运行期只读。

> **同样没有 HTTP 接口。** 查询发生在 Node 侧
> （`node-backend/src/modules/nl-intent/repositories/poi.repo.ts`）：
> 按 `name_norm` 全等 → `aliases` 别名 → 互相包含 三档匹配，命中后用
> `ST_Transform(…,32646)` 减原点算局部米制，算法只吃那套 x/y。

| 表 | 内容 | 谁来写 |
|----|------|--------|
| `pois` | 拉萨地名：正式名、归一化名、别名、类别、WGS84 经纬度、PointZ | 灌库脚本 |

### 灌库

```bash
uv run --no-sync python scripts/seed_pois_lhasa.py            # 幂等：先清空再写
uv run --no-sync python scripts/seed_pois_lhasa.py --dry-run  # 只统计不写库，看覆盖度抽查
```

数据源都在本机：

| 来源 | 内容 |
|------|------|
| `D:/西藏/planet_89.753,29.246_92.610,31.044-geopackage/*.gpkg` | OSM points（1415 个命名点）+ multipolygons（504 个命名面）。地标几乎都是面，取外环面积质心，所以布达拉宫/大昭寺/罗布林卡都能落上 |
| `D:/西藏/_work/baidu_poi.csv` | 374 条百度 POI（已 GCJ-02 → WGS84），补 OSM 缺的酒店/学校/医院/政府 |

当前 **1687 条**。脚本会打印 `布达拉宫 / 大昭寺 / 罗布林卡 / 色拉寺 / 哲蚌寺 / 八廓街` 的命中情况，
`✓` 精确命中、`~` 只能模糊命中、`✗` 未收录。

### 命名归一（两侧必须一致）

```
norm(name) = NFKC → 小写 → 只保留 [0-9a-z 中文]
core(name) = 第一个括号之前的部分，再 norm
```

`scripts/seed_pois_lhasa.py:norm()` 与 Node 的 `poi.repo.ts:normPlace()` 是同一套规则：
改一侧必须改另一侧，否则 Node 拿自己算的 key 去查库里另一套 `name_norm`，永远查不中。

## 无人机机队（拉萨 10 架）

自然语言的「派两架无人机去大昭寺」需要真实候选池，`uavs` 表就是它。
脚本按 10 个拉萨城区停放点写入（布达拉宫广场、八廓街、罗布林卡、色拉寺、哲蚌寺、
拉萨站、柳梧新区、纳金东路、堆龙德庆、北郊娘热路），机型覆盖 2.5~8 kg 载荷、
480~1500 Wh 电池。

```bash
uv run --no-sync python scripts/seed_uavs_lhasa.py              # 幂等 upsert（按 id）
uv run --no-sync python scripts/seed_uavs_lhasa.py --dry-run    # 只看选址，不写库
uv run --no-sync python scripts/seed_uavs_lhasa.py --status in_flight   # 换状态
```

两个必须知道的口径：

- **`uavs.position` 存的是局部米制，不是经纬度。** 列声明是 `geometry(PointZ,4326)`
  但全系统算法吃平面米制（与 `airspace_*` 同源，原点 91.13E/29.65N）；Node 的
  `resource.repo.ts` 直接取 `ST_X/ST_Y` 原样透传。脚本用
  `ST_Transform(…,32646) - 原点` 换算后写入，别手工塞经纬度。
- **停放点不能落在建筑里。** 脚本用空域模型的保守圆覆盖做净空检查，
  落在建筑轮廓内的点按 5→80 m 螺旋搜索最近的空地（实测 10 个点有 2 个被外移）。

## ORM 模型


共 10 张表，表结构全部由 Alembic 迁移管理（见下方「数据库」）。

每张表的完整**列定义、索引、写入/读取路径与 psql 速查**见 **[docs/database-schema.md](docs/database-schema.md)**；下方 ER 图仅为速览。

```mermaid
erDiagram
    UAVModel {
        string id PK "表 uavs；写入方：将来 Node"
        geometry position "POINT_Z (PostGIS)"
        float speed
        float max_payload
        float battery
        string status
    }
    TaskModel {
        string id PK "表 tasks；写入方：将来 Node"
        geometry position "POINT_Z (PostGIS)"
        string priority
        float payload_weight
        float time_limit
        string status
    }
    AdaptabilityResultModel {
        integer id PK "表 adaptability_results；写入方：Python"
        string uav_id
        string task_id
        boolean capable
        float score
        jsonb reasons
    }
    RiskRecordModel {
        integer id PK "表 risk_records；写入方：Python"
        string uav_id
        string task_id
        string risk_level
        float collision_risk
        float weather_risk
        float battery_risk
        float overall_score
        jsonb details
    }
    PathPlanModel {
        integer id PK "表 path_plans；写入方：Python"
        string uav_id
        string task_id
        string algorithm
        jsonb waypoints
        float total_distance
        float estimated_time
    }
    AllocationRunModel {
        uuid id PK "表 allocation_runs；写入方：Python"
        string algorithm
        jsonb params
        integer assigned_count
        integer unassigned_count
        float duration_ms
    }
    AllocationItemModel {
        integer id PK "表 allocation_items；写入方：Python"
        uuid run_id FK
        string uav_id
        string task_id
        float estimated_cost
    }
    FlightSnapshotModel {
        integer id PK "表 flight_snapshots；写入方：Python"
        string uav_id
        float ts "仿真时间戳（秒）"
        geometry position "POINT_Z (PostGIS)"
        float battery_remaining
        boolean is_anomaly
        jsonb anomaly_reasons
    }
    FlightAlertModel {
        integer id PK "表 flight_alerts；写入方：Python"
        string uav_id
        string message
    }
    FlightLogModel {
        string id PK "表 flight_logs；写入方：Python（暂无写入方）"
        string uav_id "逻辑引用 uavs.id"
        geometry track "LINESTRING Z (PostGIS)"
        vector embedding "pgvector 128 维"
        datetime start_time
        datetime end_time
        float total_distance
    }

    AllocationRunModel ||--o{ AllocationItemModel : "run_id"
```

- `uavs`：写入方是**将来接入的 Node 后端**。Node 尚未接库，本轮暂由 Python 的 `/uavs` 端点代写，Node 就绪后 Python 退化为只读。
- `tasks`：写入方同样是**将来接入的 Node 后端**，Python 目前只读、无写入方。
- 其余 8 张表：**Python 写入**。其中 `flight_logs` 当前暂无写入方（表与列已建好，等「飞行会话」概念落地再接入）。
- `uav_id` / `task_id` 列目前是逻辑引用，除 `allocation_items.run_id` 外没有数据库外键约束。

## 内置算法

| 类别 | 算法 | 说明 | 适用场景 |
|------|------|------|----------|
| 路径规划 | `pp1` | RRT 初始化 + 连续轨迹优化（path_planning1 库） | 静态障碍（建筑/禁飞区），最短飞行时间 |
| 路径规划 | `astar` / `rrt` | **兼容别名**，执行体是 `pp1`（旧实现已删除） | 只为兼容旧调用 |
| 任务分配 | `hungarian` | 匈牙利算法 | 最优一对一匹配，小规模 |
| 任务分配 | `auction` | 拍卖算法 | 分布式竞价，大规模动态场景 |
| 任务分配 | `de` | 离散差分进化 | 多机多任务，多约束场景 |
| 任务分配 | `cw` | Clarke-Wright 节约算法 | 构造启发式，多机多任务初始解 / DE 热启动 |

任务分配仍是本项目自研实现（`algorithms/task_allocation/`），没有依赖外部库；
外部库 `uav-path-planning1` 只提供路径规划。算法通过 `algorithms/registry.py`
统一注册，可插拔扩展。

## 开发新接口

以「② 任务适配评估」模块为例。

### 流程

```mermaid
flowchart TD
    A[1. 定义领域模型] --> B[2. 定义 Schema]
    B --> C[3. 实现 Service]
    C --> D[4. 实现 Repository]
    D --> E[5. 编写路由]
    E --> F[6. 注册路由]
    F --> G[7. 编写测试]
    G --> H[8. 验证]

    style A fill:#e1f5fe
    style B fill:#e1f5fe
    style C fill:#fff3e0
    style D fill:#fff3e0
    style E fill:#e8f5e9
    style F fill:#e8f5e9
    style G fill:#fce4ec
    style H fill:#fce4ec
```

### 请求流转

```mermaid
sequenceDiagram
    participant Client
    participant Endpoint as endpoint
    participant Schema as schema
    participant Service as service
    participant Repo as repository
    participant DB as db

    Client->>Endpoint: POST /api/v1/adaptability/evaluate
    Endpoint->>Schema: 校验请求体 (AdaptabilityRequest)
    Schema-->>Endpoint: Pydantic 模型
    Endpoint->>Service: evaluate(uav, task)
    Service->>Repo: get_uav(uav_id)
    Repo->>DB: SELECT
    DB-->>Repo: ORM 对象
    Repo-->>Service: Domain 对象
    Service-->>Endpoint: AdaptabilityResult
    Endpoint->>Schema: 包装响应
    Schema-->>Client: JSON
```

### Step 1 — 定义领域模型

```python
# domain/models.py
class AdaptabilityResult(BaseModel):
    uav_id: str
    task_id: str
    capable: bool
    score: float = Field(ge=0, le=1)
    reasons: list[str] = Field(default_factory=list)
```

### Step 2 — 定义 Schema

```python
# schemas/task_adaptability.py
class AdaptabilityRequest(BaseModel):
    uav_id: str
    task: Task
    min_battery_reserve: float = Field(default=0.2, ge=0, le=1)

class AdaptabilityResponse(BaseModel):
    result: AdaptabilityResult
```

### Step 3 — 实现 Service

```python
# services/task_adaptability/service.py
def evaluate(uav: UAV, task: Task, min_battery_reserve: float = 0.2) -> AdaptabilityResult:
    # 载荷检查、电量检查、航程检查...
    return AdaptabilityResult(uav_id=uav.id, task_id=task.id, capable=True, ...)
```

### Step 4 — 实现 Repository

```python
# repositories/uav_repo.py
class UAVRepository(InMemoryRepository[UAV, str]):
    def find_by_status(self, status: str) -> list[UAV]:
        return [u for u in self._store.values() if u.status == status]
```

### Step 5 — 编写路由

```python
# api/v1/endpoints/task_adaptability.py
@router.post("/evaluate", response_model=AdaptabilityResponse)
async def evaluate_adaptability(req: AdaptabilityRequest) -> AdaptabilityResponse:
    result = service.evaluate(uav, req.task, req.min_battery_reserve)
    return AdaptabilityResponse(result=result)
```

### Step 6 — 注册路由

```python
# api/v1/api.py
api_v1_router.include_router(adapt_router, prefix="/adaptability", tags=["② 任务适配评估"])
```

> **业务模块固定 6 个（①~⑥），不要新增编号栏目。** 新能力挂到已有模块下 ——
> 统筹求解就是挂在 ⑤ 航线规划（`POST /paths/solve`）。空域建模是反面例子：
> 数据只落库，由 ⑤ 的 `model_id` 模式消费，不对外开口子。

### Step 7 — 编写测试

```python
# tests/test_task_adaptability.py
def test_evaluate_capable():
    uav = UAV(id="uav-1", position=Position(x=0, y=0), speed=10.0, max_payload=5.0, battery=100.0)
    task = Task(id="task-1", position=Position(x=50, y=50), payload_weight=1.0)
    result = evaluate(uav, task)
    assert result.capable is True
```

### Step 8 — 验证

```bash
pytest tests/test_task_adaptability.py -v
uvicorn src.main:app --reload --host 0.0.0.0 --port 8000
# 然后访问 http://localhost:8000/docs
```

### 涉及文件

| 步骤 | 文件 | 动作 |
|------|------|------|
| 1 | `domain/models.py` | 修改 — 添加领域实体 |
| 2 | `schemas/task_adaptability.py` | 新增 — Request/Response |
| 3 | `services/task_adaptability/service.py` | 新增 — 业务逻辑 |
| 4 | `repositories/uav_repo.py` | 修改 — 添加查询方法 |
| 5 | `api/v1/endpoints/task_adaptability.py` | 新增 — 路由 |
| 6 | `api/v1/api.py` | 修改 — 注册路由 |
| 7 | `tests/test_task_adaptability.py` | 新增 — 测试用例 |

## 配置

通过环境变量或 `.env` 文件配置，前缀 `UAV_`：

| 变量 | 默认值 | 说明 |
|------|--------|------|
| `UAV_DEBUG` | `false` | 调试模式 |
| `UAV_DATABASE_URL` | `postgresql+asyncpg://postgres:postgres@localhost:5432/st_risk` | 数据库连接（异步） |
| `UAV_DEFAULT_GRID_RESOLUTION` | `1.0` | 默认栅格分辨率 (m) |
| `UAV_RISK_COLLISION_THRESHOLD` | `0.7` | 碰撞风险阈值 |
| `UAV_RISK_WEATHER_THRESHOLD` | `0.6` | 气象风险阈值 |
| `UAV_RISK_BATTERY_THRESHOLD` | `0.8` | 电量风险阈值 |
| `UAV_MIN_BATTERY_RESERVE` | `0.2` | 最低电量保留比例 |

`.env` 读取顺序：仓库根 `.env` 与后端目录 `.env` 都会被加载，**后端目录的 `.env` 优先**。

## 持久化开关

| 变量 | 取值 | 默认 | 说明 |
|------|------|------|------|
| `UAV_REPOSITORY_BACKEND` | `memory` / `db` | `memory` | `memory` = 内存仓储，无需数据库即可启动；`db` = PostgreSQL（需先建库并迁移） |
| `UAV_PERSIST_RESULTS` | `on` / `off`（布尔，也接受 `true` / `false`） | `on` | 算法结果是否写入结果表；`off` 时四个算法端点（适配评估 / 风险评估 / 航线规划 / 任务分配）跳过写库 |

- `UAV_PERSIST_RESULTS` 只影响结果表（`allocation_runs` / `allocation_items` / `adaptability_results` / `risk_records` / `path_plans`）；`memory` 模式本身就不落库，故该开关在 `memory` 下无额外效果。
- `uavs` 与监控快照的写入不受 `UAV_PERSIST_RESULTS` 影响，随 `UAV_REPOSITORY_BACKEND` 切换走内存或 PostgreSQL。

## 数据库

Python 后端连库使用异步 DSN，配置项为 `UAV_DATABASE_URL`（`postgresql+asyncpg://...`）。Alembic 迁移与运行时读取同一份配置（`alembic/env.py` 调 `get_settings()`），不会出现「应用连 A 库、迁移连 B 库」。

```bash
# 1. 先建库（示例：本机 PostgreSQL；库名按 UAV_DATABASE_URL 中的名称）
createdb -U postgres st_risk
# 库需要 PostGIS + pgvector 扩展；在仓库根目录执行：
psql -U postgres -d st_risk -f infra/db/init.sql
# （Docker 环境当前镜像不含 PostGIS，限制见该文件头部说明）

# 2. 在仓库根 .env 或后端目录 .env 中设置连接串：
#    UAV_DATABASE_URL=postgresql+asyncpg://postgres:postgres@localhost:5432/st_risk
#    并把 UAV_REPOSITORY_BACKEND 设为 db

# 3. 再迁移到最新版本
alembic upgrade head
```

日常迁移操作：

```bash
# 生成迁移脚本
alembic revision --autogenerate -m "描述"

# 回滚一步
alembic downgrade -1
```

## 依赖

### 运行时

- fastapi ≥ 0.115, uvicorn[standard] ≥ 0.30
- pydantic ≥ 2.0, pydantic-settings ≥ 2.0
- sqlalchemy[asyncio] ≥ 2.0, asyncpg ≥ 0.30
- geoalchemy2 ≥ 0.15（PostGIS）
- pgvector ≥ 0.3（向量搜索）
- alembic ≥ 1.14
- `uav-path-planning1[nlp]` — **路径规划引擎**（`pyproject.toml` 里以 wheel URL 声明，
  来自 `06project-for-uav` v0.4.0 release）；附带 casadi / shapely / scipy / pyshp / pillow
- 任务分配（`hungarian` / `auction` / `de` / `cw`）是**本仓库自研实现**，不依赖外部库；
  `uav-task-allocation1`、`uav-scene-io` 未接入，也不需要安装

### 开发

- pytest ≥ 8.0, httpx ≥ 0.27
- ruff ≥ 0.5
