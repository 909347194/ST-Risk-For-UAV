# 成本感知 MPNN — 多无人机/多任务适配性评估

> 研究主线：把"无人机能不能做 + 做了要付多大代价"统一建模，再交给约束优化求全局分配。
> 本目录当前是**可运行的框架骨架**：链路贯通、契约锁定、指标与消融位留好，
> 但模型尚未训练，数值结论一律不成立。

## 1. 数据流

```
UAV/Task (领域对象)
   │  features/      → 定长向量（schema 冻结在此）
   │  graph/         → 成本矩阵 + 二部图（全连接候选边）
   │  feasibility/   → 硬约束掩码（载荷/电量/时限/航程/状态）
   │  inference/     → 适配度矩阵 S、成功概率 p̂、净效益 U
   │  assignment/    → 匈牙利/贪心求可行全局分配
   ▼
TaskAllocation[] + unassigned_tasks
```

设计上刻意区分三个概念，**不允许混用**：

| 概念 | 含义 | 取值 |
|---|---|---|
| `adaptability` | 归一化适配度 | [0,1] |
| `utility` | 扣完成本的净效益 | 可负 |
| `estimated_cost` | 综合代价（对 Node 汇报的字段） | ≥0 |

一个"能完成但亏本"的匹配：`adaptability` 可能 0.84，`utility` 为负，`feasible` 仍为 true。
把它直接压成一个"适配性分数"是这类研究最常见的论证漏洞。

## 2. 目录职责

| 目录 | 职责 | 依赖 torch |
|---|---|---|
| `features/` | 特征 schema（版本化 + 指纹）、编码器 | 否 |
| `graph/` | 成本模型（Protocol，可替换）、二部图组装 | 否 |
| `feasibility/` | 硬约束掩码，产出可读原因码 | 否 |
| `model/` | 成本门控消息传递、多任务头、多任务损失 | **是** |
| `inference/` | 引擎（heuristic 基线 / mpnn）、装配与缓存 | 否（mpnn 引擎延迟导入） |
| `assignment/` | 匈牙利（自实现，附暴力枚举等价测试）、贪心 | 否 |
| `training/` | 仿真场景、标签、数据集、训练循环、指标 | 部分 |
| `pipeline.py` | 唯一对外编排入口 | 否 |
| `compat.py` | Node 只传 ID 时的任务登记垫片 | 否 |

## 3. 三个关键设计决策

**① 成本参与消息传递，而非只在输出端减惩罚**

```python
gate = sigmoid(f(h_i, h_j, e_ij) − λᵀ c̃_ij)     # λ ≥ 0
message = gate * φ(h_i, h_j, e_ij)
```

`UAV_MPNN_*` 不需要改代码就能做消融 —— `CostAwareMPNN(ablation=...)` 支持
`full`（方案 B）/ `output_only`（方案 A）/ `no_cost`（普通 MPNN）/ `no_gate`。
这正是论文"提升到底来自哪里"那个消融实验所需的开关。

**② 模型只给分，约束与全局最优交给求解器**

每架 UAV 各自挑最高分就是局部贪心。硬约束在模型之外独立成立，
所以模型输出再高也不会让超载/超航程的匹配变成可行。

**③ 默认引擎不依赖 torch**

`heuristic-baseline` 用同一目标函数算分，作用有三：Node 今天就能联调；
torch/checkpoint 缺失时服务不整体挂掉；它本身就是论文的对照组下界。

## 4. 与 Node 的接口对齐

| Node 调用 | 路径 | 现状 |
|---|---|---|
| `allocateTasks()` | `POST /api/v1/tasks/allocate` | 契约不变；新增 `algorithm: mpnn_hungarian / mpnn_greedy` |
| `evaluateAdaptability()` | `POST /api/v1/adaptability/evaluate` | **已修正**：接受 `{uavId, taskId}`，响应顶层给出 `adaptable/score/reasons` |
| `assessRisk()` | `POST /api/v1/risk/assess` | 未改动（本分支范围外） |
| `planPath()` | `POST /api/v1/paths/plan` | 未改动（本分支范围外） |
| `health()` | `GET /api/v1/health` | 未改动 |

新增端点（只增不改，Node 不调用也不受影响）：`/mpnn/score-matrix`、`/mpnn/model`、
`/mpnn/cache/reset`。

### ⚠️ 关于 `{uavId, taskId}` 的兼容垫片

Node 目前只发 ID，但特征工程需要完整的 UAV/Task 对象。处理方式：

1. `/tasks/allocate` 收到完整对象时，顺手登记进进程内 LRU；
2. 之后只带 `taskId` 的评估请求可从登记表解析；
3. 解析不到 → `422` + `{"code": "TASK_PAYLOAD_REQUIRED"}`，并提示传 `task` 对象。

这是**兼容垫片而非设计目标**：进程重启失效、多 worker 各一份。
建议 Node 后续在请求里直接带 `uav` / `task` 完整对象（契约中已声明为可选字段）。

## 5. 运行

```bash
# 默认：heuristic 基线，无需 torch
uv run dev

# 训练（需 torch）
uv sync --extra mpnn
python -m src.mpnn.training.trainer --epochs 20 --train-size 512 --out artifacts/mpnn.pt

# 启用模型（先跑自检确认加载成功）
UAV_MPNN_ENGINE=mpnn UAV_MPNN_MODEL_PATH=artifacts/mpnn.pt uv run dev
curl http://localhost:8000/api/v1/mpnn/model
```

| 环境变量 | 默认 | 说明 |
|---|---|---|
| `UAV_MPNN_ENGINE` | `heuristic` | `heuristic` / `mpnn` / `auto` |
| `UAV_MPNN_MODEL_PATH` | — | checkpoint 路径，`mpnn`/`auto` 必填 |
| `UAV_MPNN_DEVICE` | `cpu` | torch device |
| `UAV_MPNN_HIDDEN_DIM` / `UAV_MPNN_LAYERS` | `64` / `3` | 网络规模 |
| `UAV_MPNN_ENERGY_PER_METER_WH` | `0.1` | 每米能耗（物理成本模型） |
| `UAV_MPNN_MIN_BATTERY_RESERVE` | `0.2` | 强制保留电量比例 |
| `UAV_ADAPTABILITY_ENGINE` | `mpnn` | `/adaptability/evaluate` 默认引擎，`rule` 可切回旧规则法 |

## 6. 骨架明确留空的点（研究待办）

按优先级：

1. **模型未训练**：`model/` 的结构与形状已通，`CostAwareMessagePassing` 目前是
   最简 gated 形式（`f_θ` 为 MLP），需要替换成研究设计的成本条件化单元并做消融验证。
2. **无图批处理**：`Dataset` 现按 `batch_size=1` 喂单图。性能提升主要来自把多张
   小图拼成一张不连通大图（见 `training/dataset.py` 的 `TODO(batch)`）。
3. **边是全连接**：`n×m` 全建边，规模上去会先炸显存。需要 kNN / 距离阈值剪枝。
4. **成本模型是解析基线**：`PhysicalCostModel` 只保证量纲与单调性。要接真实航迹，
   实现一个 `PathAwareCostModel`（调 `/paths/plan`）替换即可，接口已按 Protocol 定义。
5. **风险未接风险评估模块**：`estimate(..., risk_override=...)` 已留注入口，
   应把 `/risk/assess` 的结果作为 `R_ij` 传入，而不是自算一个近似值。
6. **标签来源单一**：`PhysicalLabeler` 只用物理模型生成标签。论文需要换成
   仿真执行结果 / 历史任务记录 / 专家评分，并做跨分布（`profile`）验证。
7. **校准缺失**：成功概率尚未做概率校准（`training/metrics.py` 里有 Brier/AUC，
   但没接校准流程），不能把输出直接当"任务成功概率"对外承诺。
8. **解释性只有原因码**：当前能说明"为什么不可行"，还不能说明"为什么分数高"。
   可考虑边级注意力权重导出（`embedding` 已从网络返回）。

## 7. 测试

```bash
uv run test                                     # 全量
pytest tests/test_mpnn_framework.py -v          # 本模块
```

覆盖：特征维度/schema 指纹稳定、图与掩码形状、匈牙利与暴力枚举等价、
端到端分配（含"无解不算错误"）、Node camelCase 契约、指标正确性、仿真可复现。
网络前向测试在未装 torch 时自动 skip。
