# 无人机与任务匹配 · 成本感知 MPNN v3

任务分配默认使用 MPNN v3。结果为规划建议，仿真成功概率未经实飞校准。

## 接入与升级

在 Python 后端目录执行 `.venv\Scripts\python.exe -m alembic upgrade head`。共享业务库应到达版本 `35a7e0da82cc`。既有无人机未登记的设备保持为空，不能满足相应要求。按实物填写机型、传感器，避免把缺失数据当作已配备。已使用 Alembic 管理的表无需重复运行 Drizzle 建表。

Node 的 `POST /api/v1/nl/parse` 接受自然语言和按任务下标传入的 `locations`；确认值覆盖模型输出。每点可提供 `allowed_models`、`required_sensors` 和正整数 `required_uavs`。设 `execute=true` 直接请求分配。明确锁定到机的指令保留人工分组。

* `auto` 先满足多机任务，再对其余任务按轮匹配。每轮用 MPNN 净效益和可行矩阵做匈牙利匹配，按最小增量距离插入航点。多轮属于启发式求解，无全局最优保证。
* `mpnn_hungarian` 严格一对一，`mpnn_multi` 允许同机串飞、一任务多机。每个任务的 `required_uavs` 缺省为 1。若为 2，则两架机必须各自满足全部设备与载荷要求，缺一则整组不分配。不支持拆分载荷、同步到达和中途补电。
* 每条路线按出发点返航，按整趟总载荷、总航时和电量检查。任务时限含返程。同一任务可出现在不同机的 `sorties` 中，历史记录按不同任务 ID 计数。显式指定旧算法仍可对照。

## 使用

工作台 → 工具 → 适配 → 任务适配评估，选择成本感知 MPNN 或规则评估。机队窗口填写每架无人机的实际设备，适配窗口填写任务最低要求。在同一批量请求中，所有候选机参与一张图。推荐机为可行集合中得分最高者，负净效益也可能入选。旧 /api/v1/mpnn 路由仅作兼容，不单列业务模块。

从 apps/server/python-fastapi-backend 启动现有 FastAPI 服务。默认读取 src/mpnn/model_v3.npz，使用 NumPy CPU 推理。无须安装 Torch。独立评估接口设置 UAV_MPNN_ENGINE=heuristic 可切回基线，auto 在权重不可用时回落基线，mpnn 加载失败会报错。设置 UAV_MPNN_MODEL_PATH 可改用其他 v3 权重，.pt 需要 PyTorch。更换同路径权重后重启进程或 POST /api/v1/adaptability/cache/reset。

| 接口 | 用途 |
|---|---|
| GET /api/v1/adaptability/model | 验证 engine 为 cost-aware-mpnn 且 available 为 true |
| POST /api/v1/tasks/allocate | 默认 auto，可指定 mpnn_hungarian 或 mpnn_multi |
| POST /api/v1/adaptability/score-matrix | 同样的 uavs 和 tasks，去掉 algorithm，添加 include_pairs=true 获取配对明细 |
| POST /api/v1/adaptability/batch | 传入 uavs、task、engine（mpnn 或 rule）及 min_battery_reserve |
| POST /api/v1/adaptability/evaluate | 传入单个 uav 和 task。仅按 taskId 查询依赖进程内登记缓存 |

~~~json
{
  "algorithm": "mpnn_hungarian",
  "uavs": [{"id":"U1","position":{"x":0,"y":0},"speed":15,"battery":300,"max_payload":2,"airframe_model":"Rescue","sensors":{"thermal_width_px":640,"rtk":true}}],
  "tasks": [{"id":"T1","position":{"x":350,"y":210},"payload_weight":1,"priority":"high","time_limit":300,"allowed_models":["Rescue"],"required_sensors":{"thermal_width_px":320,"rtk":true}}]
}
~~~

直接请求 Python 时使用同一局部米制坐标系，速度 m/s，电量 Wh，载荷 kg，时限秒。Node 的 assign_tasks 支持指定 algorithm，按唯一 ID 读取 PostGIS 的 idle 无人机和 pending 任务。工作台在前端按空域模型原点将经纬度换算成局部米制。Node 直接读取 PostGIS 的 X、Y、Z，缺少高度时按 0 处理。若库中电量表示百分比，需要先换算成 Wh。

## 机型与传感器

工作台使用 Alembic 管理的共享库时，在 Python 后端确认 UAV_DATABASE_URL 后运行 alembic upgrade head（版本 d63c2ac40d91）。仅采用独立 Drizzle 基线的库才使用以下方式。Node 的 Drizzle 迁移文件为 drizzle/0001_sensor_capabilities.sql。部署前在 node-backend 目录确认 DATABASE_URL 指向目标库，已有 0000 迁移记录的库使用 pnpm db:migrate。已手动建表且无 Drizzle 记录的库需先核对基线，避免重复建表。Python SQLAlchemy 共享同一组新增列，无须重复迁移。

| 表 | 数据库及 Python 参数 | Drizzle 属性 | 默认 |
|---|---|---|---|
| uavs | airframe_model | airframeModel | null |
| uavs | sensors | sensors | {} |
| tasks | required_uavs | requiredUavs | 1 |
| tasks | allowed_models | allowedModels | [] |
| tasks | required_sensors | requiredSensors | {} |

机型名由业务方定义，区分大小写。空名单允许所有机型，非空名单要求命中其中一种，未知机型不通过。机型名称不自动赋予传感器，按本架实际挂载填写。设备和需求共用以下字段，所有要求必须同时满足。省略的数值按 0、RTK 按 false 处理。未知传感器键会返回 422。

| 属性 | 量纲 | 比较 |
|---|---|---|
| rgb_mp | 可见光百万像素 | ≥ 最低值 |
| thermal_width_px | 热成像水平像素数 | ≥ 最低值 |
| lidar_points_per_s | 激光雷达点/秒 | ≥ 最低值 |
| multispectral_bands | 多光谱波段数 | ≥ 最低值 |
| rtk | 是否支持 RTK | 要求 true 时必须具备 |

所有分配器都执行能力过滤。普通 hungarian 和 auction 仍按原距离策略评分，不具备 MPNN 的完整资源复查。单对 result.capability_ok 和矩阵 pairs[].capability_ok 表示能力达标。MODEL_NOT_ALLOWED 代表机型不符，SENSOR_INSUFFICIENT_ 加字段大写名表示具体设备不足。

数值型传感器余量取各项 实际值/要求值 − 1 的最小值，最高为 1，没有数值要求时为 1。RTK 和机型只作硬约束。神经网络学习合格配对的性能差异，机型名称不作为类别输入。旧数据无传感器信息时只能满足无对应要求的任务。

## 模型与决策

- 二部图含 17 维无人机、14 维任务和 10 维配对特征。图构建时屏蔽绝对坐标，保留相对距离。包括载荷占比、传感器余量、机型许可标记，成本向量采用归一化能耗、时间、风险及能力缺口。
- 两层消息传递，隐藏宽度 32。每条可行边的门控为 sigmoid(MLP(端点嵌入, 成本) − 成本之和)。双向按可行邻居数取均值，残差更新和层归一化。不可行边不参与聚合或损失。
- 成功概率和风险用 sigmoid，能耗与时间在物理估计基础上预测 ±50% 的乘性修正。损失为软标签逐边 BCE 和三项 Huber 之和。
- 先按状态、载荷、往返航程、可用电量和时限筛选，再取物理估计和网络预测的较大能耗、较长耗时复查。默认预留 20% 电量，基础能耗 0.1 Wh/m。未接入实际航线、气象或外部风险栅格。
- 净效益 = 优先级价值 × 成功概率 − 0.35 × 能耗/100 − 0.25 × 耗时/600 − 0.20 × 风险 − 0.20 × 能力缺口。可行边适配度为 sigmoid(2 × 净效益)。不可行边分数归零。现有匈牙利求解器优先最大化可行分配数，再最大化净效益，允许负效益任务。适配度 0.5 是展示阈值，不是强制拒单线。

## 训练和复现

后端目录下执行。单环境复现需要项目依赖和 PyTorch。此次训练由后端环境生成 NPZ，独立的 PyTorch 2.7.1 环境读取相同张量，CPU 单线程，随机种子 42，单图训练。128 张验证图上 NumPy 和 PyTorch 四个归一化输出最大绝对差小于 0.000001。

~~~sh
python -m src.mpnn.training.snapshot
python -m src.mpnn.training.trainer --epochs 16 --train-size 1280 --val-size 128 --out artifacts/v3/mpnn.pt
python -m src.mpnn.training.export artifacts/v3/mpnn.pt src/mpnn/model_v3.npz
python -m src.mpnn.training.evaluate > artifacts/v3/evaluation.json
python -m pytest -q
~~~

模拟机型 Scout、Rescue、Survey、Agro 分别以可见光、热成像、激光雷达、多光谱为主，允许挂载变化。任务随机指定传感器组合，10% 额外限定机型。每对模拟 96 次执行，风扰动标准差 0.12，能耗倍率为 1 + 0.30 × 载荷占比² + 扰动，时间倍率为 1 + 0.08 × 载荷占比 + 0.8 × 扰动，下限 0.5。传感器采集失败概率设为 0.25 × (1 − 截断到 [0,1] 的余量)²。电量、时限及采集均达标的比例乘以 (1 − 0.25 × 修正风险) 得到成功概率标签。以上参数均为模拟假设。

artifacts/v3/train.npz 和 validation.npz 分别包含 1280 张常规图与 128 张高密度图，种子 0–1279 与 10000–10127。sizes 各行是无人机数、任务数，节点按图拼接，边和标签在图内按无人机优先顺序展开。训练集 39197 个配对中 10031 个通过初筛，验证集 13364 个配对中 3008 个通过初筛。history.json 记录 16 轮损失，第 15 轮验证损失最低，为 0.319008。

## 测试结果

artifacts/v3/test.jsonl 按行保存场景、原始 API 对象和目标矩阵。每类 128 图，起始种子依次为 20000、21000、22000、23000。evaluate 按相同种子重建，标签扰动种子另加 1000000。下表 MAE 仅统计有机型或传感器要求且初筛可行的配对，基线为同一硬约束下的启发式评分。

| 场景 | 基线 MAE | MPNN MAE | 复查后派单数 |
|---|---:|---:|---:|
| 常规 | 0.1664 | 0.0268 | 358 |
| 高密度 | 0.1521 | 0.0234 | 671 |
| 低电量 | 0.1986 | 0.0480 | 241 |
| 大范围 | 0.1772 | 0.0300 | 982 |

90216 对中 38225 对存在机型或传感器不符，可能同时违反其他约束。7134 对通过初筛，含 4149 对带能力要求的配对。全体初筛可行配对 MAE 从 0.1330 降至 0.0226，带要求子集从 0.1649 降至 0.0275。同一初筛集合下各派 2387 单，仿真效益由 93.73 增至 111.34。启用资源复查后派出 2252 单，逐条验证没有违反能力要求。大范围场景复查后总效益仍为 −117.96，受优先最大化派单数的策略影响。该对比没有隔离单个特征贡献，也没有验证真实设备性能。

## 联调记录

在隔离 PostgreSQL 18 + PostGIS 库中先执行 0000、插入旧格式记录、再执行 0001，核对旧记录的设备和需求均为空。加入 Rescue 机型 U2，配备 640 像素热成像和 RTK。任务 T 要求 Rescue、热成像宽度至少 320 和 RTK。Node 注册的 allocation.assign Worker 经 Drizzle 加载 U1 和 U2，调用 FastAPI 的 mpnn_hungarian，返回 U2 → T。测试实例已停止，未修改业务库。当前版本的迁移见上方接入与升级。
