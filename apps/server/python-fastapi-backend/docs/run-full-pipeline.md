# 手动跑全流程（拉萨城关区：自然语言 → 任务分配 → 航线规划）

一条流水线需要 **3 个常驻进程**：PostgreSQL、Python 服务（8000）、Node 服务（3000），
然后在第 4 个终端跑流水线脚本。

下面命令全部在 `apps/server/python-fastapi-backend/` 下执行（除标注 `仓库根` 的）。
Python 一律用 **项目 uv 环境**：`uv run --no-sync python ...`。
`--no-sync` 不能省——`uv.lock` 里的 wheel 指向 GitHub release，受限网络下会拉取失败。

---

## 0. 一次性准备

```bash
# 0.1 依赖（已装可跳过）
uv pip install -e ".[dev]"
uv pip install geopandas rasterio pyogrio pyproj \
  --index-url https://pypi.tuna.tsinghua.edu.cn/simple

# 0.2 Node 依赖（node_modules 已存在可跳过）
cd apps/server/node-backend && npm install && npm run build && cd ../../..

# 0.3 配置：仓库根 .env 至少要有
#   DATABASE_URL / UAV_DATABASE_URL（同一个库）
#   DEEPSEEK_API_KEY（NL 解析用）
#   NODE_API_PORT=3000 / PYTHON_API_PORT=8000
#   UAV_REPOSITORY_BACKEND=db

# 0.4 数据（已灌可跳过）
uv run --no-sync python -c "
import asyncio, asyncpg
from pathlib import Path
dsn=[l.split('=',1)[1].strip() for l in Path('../../../.env').read_text(encoding='utf-8').splitlines()
     if l.startswith('UAV_DATABASE_URL=')][0].replace('+asyncpg','')
async def m():
    c=await asyncpg.connect(dsn)
    for t in ('pois','uavs','airspace_models'):
        print(t, await c.fetchval(f'select count(*) from {t}'))
    await c.close()
asyncio.run(m())"
# 期望：pois 1687、uavs 11、airspace_models 1
```

首次空库要按顺序灌：

```bash
uv run --no-sync alembic upgrade head                       # 建表
uv run --no-sync python scripts/build_airspace_lhasa.py ...  # 空域模型（障碍圆）
uv run --no-sync python scripts/seed_pois_lhasa.py            # 地名库 1687 条
uv run --no-sync python scripts/seed_uavs_lhasa.py            # 机队（idle 状态）
uv run --no-sync python scripts/build_world_lhasa.py          # 世界目录（建筑 + DEM）
```

---

## 1. 启动三个进程（各开一个终端）

**终端 A — PostgreSQL**（Windows 服务方式，已启动可跳过）

```powershell
Get-Service postgresql*            # 看状态
Start-Service postgresql-x64-16    # 名字按实际安装版本
```

**终端 B — Python 服务（8000）**

```bash
cd apps/server/python-fastapi-backend
uv run --no-sync uvicorn src.main:app --host 127.0.0.1 --port 8000
```

**终端 C — Node 服务（3000）**

```bash
cd apps/server/node-backend
npm start            # 跑 dist/；改了源码先 npm run build
# 有 pnpm 时等价于：pnpm dev:node（nest watch，会删 dist 重建）
```

确认就绪：

```bash
curl -s -o /dev/null -w "py=%{http_code}\n"   http://127.0.0.1:8000/docs
curl -s -w "\n" http://127.0.0.1:3000/api/v1/nl/health
# py=200
# {"provider":"deepseek","model":"deepseek-flash",...,"apiKeyConfigured":true}
```

`apiKeyConfigured` 为 `false` 说明 `.env` 的 `DEEPSEEK_API_KEY` 没加载，NL 会 502。

---

## 2. 跑流水线（终端 D）

```bash
cd apps/server/python-fastapi-backend

# 默认指令：派三架去布达拉宫、大昭寺、罗布林卡、色拉寺巡检，最后回最近机巢
uv run --no-sync python scripts/run_lhasa_pipeline.py --max-uavs 2
```

正常输出（实测，2 架机）：

```
① 自然语言      LLM=deepseek/deepseek-flash 任务数=4  11.6s
② 地名 → 坐标   布达拉宫 / 大昭寺 / 罗布林卡 / 色拉寺
③ 机队          2 架：uav-lh-01、uav-lh-02
④ 任务包        2 巢 / 2 机 / 4 任务；frame_hash=adbf17db5922
⑤ 任务分配      cw：4 条分配，未分配 0 个 0.4s
⑥ 航线规划      6/6 段成功，17.15 km，15.0 min
全流程 39.7 s
```

### 常用变体

```bash
# 自定义指令 + 换分配算法（cw / de / hungarian / auction）
uv run --no-sync python scripts/run_lhasa_pipeline.py \
  --instruction "派两架无人机去大昭寺和罗布林卡巡检" --algorithm de

# 不启 Node，只走 pois 地名匹配（验证规划侧，秒级、不耗 LLM）
uv run --no-sync python scripts/run_lhasa_pipeline.py --no-nl --max-uavs 2

# 关掉百度地理编码兜底（pois 未命中时直接报错）
uv run --no-sync python scripts/run_lhasa_pipeline.py --no-geocode

# 换巡航真高（默认 30 m AGL）
uv run --no-sync python scripts/run_lhasa_pipeline.py --agl 50
```

---

## 3. 看产物

```bash
data/missions/lhasa_chengguan_demo/    # mission/nests/uavs/tasks.json（scene_io 校验过）
data/results/lhasa_chengguan_demo/
  run.json    # 每段：长度、时长、净空、求解耗时、failure_code
  map.html    # 浏览器打开看航迹（真实建筑 + DEM）
```

`run.json` 里每段 `ok=false` 时看 `failure_code`：

| failure_code | 含义 | 处理 |
|---|---|---|
| `start_or_goal_blocked` | 起终点落在建筑里 | 流水线已做 12 m 螺旋吸附，还报就换地名 |
| `out_of_flight_band` | z 超出 world 高程带 | 改 `--agl` 或检查 DEM |
| `no_path` | 走廊被完全堵死 | 放宽 `params` 或缩小区间 |
| `path_clearance_violated` | 解出来的航迹擦楼 | 提高净空后重跑 |

---

## 4. 排错

| 现象 | 原因 | 处理 |
|---|---|---|
| `pnpm: command not found` | 本机没装 pnpm | 用 `npm start` / `npm run build`，或 `corepack enable pnpm` |
| `Failed to download uav-path-planning1 ... github.com` | `uv run` 不带 `--no-sync` | 加 `--no-sync` |
| `ModuleNotFoundError: path_planning1` | 用了裸 `python`（落到系统解释器） | 改成 `uv run --no-sync python` |
| `The EPSG code is unknown` | 系统 `PROJ_LIB` 指向 PostgreSQL 旧 proj.db | 只在建世界时出现，`build_world_lhasa.py` 已内置覆盖；自己写脚本时照抄开头那段 |
| ① 打印 `NL 返回 000` | Node 3000 没起 | 起 Node，或先 `--no-nl` 跑通规划侧 |
| ① 打印 `NL 返回 422` | 地名不在 pois 里 | 自动走百度地理编码兜底；仍失败会列出 `✗ 地名 reason` |
| ③ 报「库里没有 idle 的 uav-lh-* 机」 | 机队不是 idle | `uv run --no-sync python scripts/seed_uavs_lhasa.py --status idle` |
| ⑤ 报连接失败 | Python 8000 没起 | 起服务，或检查 `.env` 的 `PYTHON_API_PORT` |
| ⑥ 全部 `out_of_flight_band` | `--agl` 太高 | 降到 30 |

### 分步自测（不想一上来就跑全流程时）

```bash
uv run --no-sync pytest tests/test_api_node_contract.py tests/test_path_planning_pp1.py -q
uv run --no-sync python scripts/e2e_node_live.py          # Node↔Python 契约，退出码 0 即通
uv run --no-sync python scripts/e2e_nl_allocate.py --skip-llm   # 只查端点存活
```
