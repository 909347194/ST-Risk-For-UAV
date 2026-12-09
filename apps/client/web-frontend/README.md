# ST-Risk UAV Service — Web Frontend

无人机任务分配与风险评估系统前端，基于 Vue 3 + TypeScript 构建。

## 技术栈

- **框架**：Vue 3（Composition API）
- **语言**：TypeScript
- **构建工具**：Vite
- **状态管理**：Pinia
- **路由**：Vue Router 4
- **HTTP 客户端**：Axios
- **包管理**：pnpm（monorepo workspace）

## 快速开始

```bash
# 安装依赖（monorepo 根目录执行）
pnpm install

# 启动开发服务
pnpm run dev:web

# 构建
pnpm run build:web

# Lint
pnpm run lint:web

# 单元测试
pnpm run test:web

# 类型检查
pnpm run typecheck

# 清理产物
pnpm run clean:web
```

开发服务默认运行在 http://localhost:5173。

## 架构

### 双后端调用

```mermaid
graph LR
    FE[前端 :5173] -->|/api/v1/*| NODE[Node :3000]
    FE -->|/api/python/*| PY[Python :8000]

    FE -.->|共享类型| SHARED[shared-ts]
    NODE -.->|共享类型| SHARED
```

| 路径前缀 | 目标 | 说明 |
|----------|------|------|
| `/api/v1/*` | Node NestJS :3000 | Agent 业务逻辑、资源管理 |
| `/api/python/*` | Python FastAPI :8000 | 算法计算（Vite 重写为 `/api/v1`） |

### 模块化结构

```mermaid
graph TB
    subgraph modules["modules/ — 业务模块"]
        W[workspace<br/>工作台：对话 + 地图 + 面板]
    end

    subgraph api["api/ — 按后端分离"]
        A1[python/]
        A2[node/]
    end

    modules -->|可引用| api

    style modules fill:#e3f2fd
    style api fill:#e8f5e9
```

> 目前只有 `workspace` 一个模块。原先的 home / uav / agent / monitoring / planning
> 五个页面都是 TODO 占位且从未接进路由，`shared/` 层也没有任何模块引用，已一并删除。
> 新增模块时再按下面的规则建目录。

### 目录结构

```
src/
├── main.ts                    # 应用入口
├── App.vue                    # 根组件
│
├── modules/                   # 业务模块（内聚）
│   └── workspace/             #   工作台（唯一真实页面）
│       ├── pages/WorkspacePage.vue
│       ├── components/        #   AppSidebar / AppTopBar / MapView / RightPanel /
│       │                      #   ToolDrawer / FleetDialog / TaskPointDialog / ToastHost
│       ├── composables/       #   useViewport（断点）
│       ├── stores/            #   session / fleet / mission / ui
│       └── lib/               #   geo / format / space
│
├── api/                       # API 客户端（按后端分离）
│   ├── http.ts                #   Axios 实例工厂
│   ├── python/index.ts        #   → Python FastAPI
│   ├── node/index.ts          #   → Node NestJS
│   └── index.ts               #   统一导出
│
├── styles/main.css            # 设计 token + 公共控件样式（唯一 token 来源）
│
└── router/
    └── index.ts
```

### 路由表

| 路径 | 页面组件 |
|------|----------|
| `/` | `WorkspacePage` |
| `/:pathMatch(.*)*` | 重定向到 `/` |

### 设计系统

所有颜色 / 字号 / 圆角 / 阴影 / 间距都在 `src/styles/main.css` 的 `:root` 里定义，
组件通过 CSS 变量引用，**不要再在组件里写死色值或 9px、10px 这类字号**（最小 `--fs-xs` = 11px）。

公共类：`.btn`（含 `.primary/.ghost/.danger/.sm/.block`）、`.icon-btn`、`.input/.select/.textarea`、
`.field`、`.tag`（含 `.ok/.warn/.danger/.info`）、`.dot`、`.card`、`.mini`、`.seg`、`.chip`、
`.banner`、`.overlay/.dialog`、`.empty`、`.skeleton`、`.spinner`。

布局断点（`composables/useViewport.ts`）：

| 断点 | 行为 |
|------|------|
| `< 1400px` | 侧栏默认折叠成 56px 图标条 |
| `< 1100px` | 右栏与工具抽屉改浮层（带遮罩），顶栏出现「面板」开关 |

### API 方法

#### nodeApi（→ Node NestJS）

| 方法 | 说明 |
|------|------|
| `executeAgentTask` | 执行 Agent 任务 |
| `createUav` | 创建无人机 |
| `listUavs` | 获取无人机列表 |
| `getUav` | 获取单个无人机详情 |
| `health` | 健康检查 |

#### pythonApi（→ Python FastAPI）

| 方法 | 说明 |
|------|------|
| `planPath` | 航线规划 |
| `allocateTasks` | 任务分配 |
| `assessRisk` | 风险评估 |
| `evaluateAdaptability` | 适应性评估 |
| `listPathAlgorithms` | 获取可用路径算法列表 |
| `listAllocationAlgorithms` | 获取可用分配算法列表 |

### Vite 代理配置

```typescript
// vite.config.ts
server: {
  proxy: {
    '/api/v1': {
      target: 'http://localhost:3000',   // Node NestJS
      changeOrigin: true,
    },
    '/api/python': {
      target: 'http://localhost:8000',   // Python FastAPI
      changeOrigin: true,
      rewrite: (path) => path.replace(/^\/api\/python/, '/api/v1'),
    },
  },
}
```

### 各层职责

| 层 | 目录 | 职责 |
|---|------|------|
| 业务模块 | `modules/` | 功能内聚：pages + components + stores + composables + lib |
| API 层 | `api/` | HTTP 客户端，按后端分离 |
| 样式 | `styles/` | 设计 token + 公共控件类 |
| 路由 | `router/` | Vue Router 配置 |

## 依赖方向规则

```mermaid
graph LR
    M[modules] -->|可引用| A[api]
    M1[module A] -.->|禁止| M2[module B]
```

| 规则 | 说明 |
|------|------|
| modules → api | ✅ 只能通过 `api/` 封装函数 |
| modules → modules | ❌ 禁止互相引用 |
| 直接使用 Axios | ❌ 必须通过 api 层封装函数 |

## API 分离

```typescript
// api/index.ts — 统一导出
export { pythonApi } from './python';  // 算法
export { nodeApi } from './node';      // Agent
```

模块内通过 composables 调用：

```typescript
// modules/uav/composables/useUav.ts
import { nodeApi } from '@/api';

export function useUav() {
  async function fetchUavs() {
    return nodeApi.listUavs();
  }
  return { fetchUavs };
}
```

## 共享类型

通过 `@st-risk/shared-ts` 与 Node 后端共享：

```typescript
import type { UAV, UAVStatus } from '@st-risk/shared-ts';
```

## 开发新模块

### 流程

```mermaid
flowchart TD
    A[1. 创建模块目录结构] --> B[2. 编写页面组件]
    B --> C[3. 创建 composables 调用 API]
    C --> D[4. 添加路由]

    style A fill:#e3f2fd
    style B fill:#e3f2fd
    style C fill:#e8f5e9
    style D fill:#e8f5e9
    style E fill:#fff3e0
```

### Step 1 — 创建模块目录

```
src/modules/new-feature/
├── pages/              # 页面组件
└── index.ts            # 统一导出
```

### Step 2 — 编写页面组件

```vue
<!-- modules/new-feature/pages/ListPage.vue -->
<template>
  <div>...</div>
</template>
```

### Step 3 — 创建 composables 调用 API

```typescript
// modules/new-feature/composables/useFeature.ts
import { nodeApi } from '@/api';  // ✅ 通过 api 层

export function useFeature() {
  async function fetchData() {
    return nodeApi.someMethod();
  }
  return { fetchData };
}
```

> ⚠️ 严禁直接使用 Axios，必须通过 `@/api` 封装函数。

### Step 4 — 添加路由

```typescript
// router/index.ts
{ path: 'new-feature', component: () => import('@/modules/new-feature/pages/ListPage.vue') }
```

### Step 5 — 状态放哪

模块内部状态放模块自己的 `stores/`（参考 `workspace/stores`）。只有被 2 个以上模块
共用的才考虑新建 `src/shared/`，目前没有这一层。

模块 index.ts 统一导出：

```typescript
// modules/new-feature/index.ts
export { default as ListPage } from './pages/ListPage.vue';
```

## 环境变量

| 变量 | 默认值 | 说明 |
|------|--------|------|
| `VITE_NODE_API_URL` | `/api/v1` | Node 后端代理路径 |
| `VITE_PYTHON_API_URL` | `/api/python` | Python 后端代理路径 |

## 依赖

### 运行时

- vue ^3.5
- vue-router ^4.5
- pinia ^3.0
- axios ^1.7
- @st-risk/shared-ts（workspace 内部包）

### 开发

- vite ^6.0
- @vitejs/plugin-vue
- vue-tsc, typescript ^5.7
- vitest
