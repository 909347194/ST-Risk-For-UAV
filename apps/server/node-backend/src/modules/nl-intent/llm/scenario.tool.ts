// NL → 结构化输出工具 schema（TypeBox）
//
// 用 pi-ai 的「工具调用」模式：定义 emit_plan，强制 LLM 把自然语言解析成
// 符合下面 schema 的 JSON，而不是自由吐文本再用正则抠。
//
// pi-ai 是 ESM-only，TypeBox 的 Type 只有运行时值，因此 schema 不能在模块
// 顶层同步构建 —— 改为首次取用时异步构建并缓存。

import type { Tool } from '@earendil-works/pi-ai';
import { importEsm } from './esm';

type TypeNamespace = typeof import('@earendil-works/pi-ai').Type;

/**
 * 构造 emit_plan 工具定义（首次调用后缓存）。
 *
 * 字段名保持 snake_case，与 Python 侧 ScenarioDescriptor 对齐；
 * 未提及的维度一律 null，交给 service 层决定怎么归一。
 */
async function buildEmitPlanTool(): Promise<Tool> {
  const { Type } = await importEsm<{ Type: TypeNamespace }>('@earendil-works/pi-ai');

  return {
    name: 'emit_plan',
    description:
      '把用户的中文自然语言任务场景描述，结构化输出为任务分配参数（场景描述符 + 任务列表）。' +
      '只输出工具调用，不要输出额外解释文字。未在用户句中提及的场景维度填 null。',
    parameters: Type.Object({
      scenario: Type.Object(
        {
          access_mode: Type.Union(
            [Type.Literal('single'), Type.Literal('multi'), Type.Null()],
            { description: 'single=单机一目标一对一指派；multi=一机多目标巡回/序列' },
          ),
          return_mode: Type.Union(
            [Type.Literal('open'), Type.Literal('depot'), Type.Literal('nest'), Type.Null()],
            { description: 'open=单程不返回；depot=返回起点/基地；nest=就近机巢' },
          ),
          cooperative: Type.Union([Type.Boolean(), Type.Null()], {
            description: '多架无人机同时打同一个目标（协同围捕）。true 表示当前不支持',
          }),
          has_dependencies: Type.Union([Type.Boolean(), Type.Null()], {
            description: '任务间有前置依赖（先A后B）。true 表示当前不支持',
          }),
          time_windows: Type.Union([Type.Boolean(), Type.Null()], {
            description: '是否有到达时间窗/deadline',
          }),
          priority_mix: Type.Union([Type.Boolean(), Type.Null()], {
            description: '任务优先级是否混合（有紧急也有普通）',
          }),
          heterogeneous: Type.Union([Type.Boolean(), Type.Null()], {
            description: '无人机机型/载荷/速度是否异构',
          }),
          charging: Type.Union([Type.Boolean(), Type.Null()], {
            description: '是否需要中途充电/换电',
          }),
          time_budget_ms: Type.Union([Type.Number(), Type.Null()], {
            description: '求解时间预算毫秒，如"1秒内"=1000；未提则 null',
          }),
          flight_altitude_m: Type.Union([Type.Number(), Type.Null()], {
            description:
              '飞行高度（米，相对地面）。用户说"80米高/高度100米/飞50米"才填；' +
              '只说"低空/高空/尽量低"这类说不清具体数值的一律 null，由前端弹框问用户',
          }),
        },
        { description: '场景描述符，service 层据此推导分配算法与充电策略' },
      ),

      /** 用户点名的机数（「两架」→2）。没说则省略 —— 不能默认填 1 或库里机数 */
      uav_count: Type.Union([Type.Number(), Type.Null()], {
        description:
          '用户明确点名的无人机数量（「派两架」=2，「三架飞机待命」=3）。' +
          '没说数量填 null，不要按任务数猜。',
      }),

      tasks: Type.Array(
        Type.Object({
          name: Type.String({ description: '任务简述，如"色拉寺巡检"/"配送点3"' }),
          place_name: Type.Optional(
            Type.String({
              description:
                '用户口中提到的**真实地名**原词，如"色拉寺""八廓街""拉萨火车站"。' +
                '坐标由后端查 POI 库得到；用户没提地名就不要填，也不要编坐标。',
            }),
          ),
          craft: Type.Optional(
            Type.Number({
              description:
                '这个点由第几架无人机负责（1 起）。用户说了「一架…另一架…」「第一架/第二架」' +
                '「剩下的那架」时必须填；用户只说「派两架去这些点」没说谁去哪，则省略。',
            }),
          ),
          priority: Type.Optional(
            Type.Union([
              Type.Literal('low'),
              Type.Literal('medium'),
              Type.Literal('high'),
              Type.Literal('urgent'),
            ]),
          ),
          required_uavs: Type.Optional(Type.Integer({ minimum: 1, description: '同一个任务需要几架不同无人机，非机队总数' })),
          allowed_models: Type.Optional(Type.Array(Type.String({ description: '允许的机型原名' }))),
          required_sensors: Type.Optional(Type.Object({
            rgb_mp: Type.Optional(Type.Number({ description: '可见光百万像素' })),
            thermal_width_px: Type.Optional(Type.Integer({ description: '热成像横向像素' })),
            lidar_points_per_s: Type.Optional(Type.Integer({ description: '激光雷达点/秒' })),
            multispectral_bands: Type.Optional(Type.Integer({ description: '多光谱波段数' })),
            rtk: Type.Optional(Type.Boolean()),
          }, { additionalProperties: false })),
          payload_weight_kg: Type.Optional(Type.Number({ description: '所需载荷 kg' })),
          time_limit_sec: Type.Optional(Type.Number({ description: '时间限制秒' })),
          x: Type.Optional(
            Type.Number({ description: '仅在用户原句明确给出 x 坐标时才填，否则省略' }),
          ),
          y: Type.Optional(
            Type.Number({ description: '仅在用户原句明确给出 y 坐标时才填，否则省略' }),
          ),
          z: Type.Optional(
            Type.Number({ description: '仅在用户原句明确给出 z 坐标时才填，否则省略' }),
          ),
        }),
        { description: '从自然语言识别出的任务列表；每个任务应尽量带上地名' },
      ),

      /** 可选：每个已识别字段的原文证据短语（供前端展示"凭什么这么判断"） */
      field_evidence: Type.Optional(
        Type.Record(Type.String(), Type.Array(Type.String()), {
          description: 'scenario 字段名 → 原句中触发该判断的短语列表',
        }),
      ),

      /** 可选：当用户描述了当前不支持的场景（协同/依赖）时，填中文原因 */
      unsupported_reason: Type.Optional(
        Type.String({ description: '不支持场景的中文原因；支持场景则省略' }),
      ),
    }),
  };
}

let toolPromise: Promise<Tool> | null = null;

/** 取 emit_plan 工具定义；构建失败不缓存，下次调用重试 */
export function getEmitPlanTool(): Promise<Tool> {
  if (!toolPromise) {
    toolPromise = buildEmitPlanTool();
    toolPromise.catch(() => {
      toolPromise = null;
    });
  }
  return toolPromise;
}
