// NL 解析请求 DTO — Zod 校验

import { z } from 'zod';

export const requirements = z.object({
  required_uavs: z.number().int().positive().optional(),
  allowed_models: z.array(z.string().trim().min(1).max(128)).optional(),
  required_sensors: z.object({
    rgb_mp: z.number().min(0).max(10000).optional(),
    thermal_width_px: z.number().int().min(0).max(100000).optional(),
    lidar_points_per_s: z.number().int().min(0).max(1e10).optional(),
    multispectral_bands: z.number().int().min(0).max(10000).optional(),
    rtk: z.boolean().optional(),
  }).strict().optional(),
});
export type Requirements = z.infer<typeof requirements>;

export const ParseRequestDto = z.object({
  /** 用户自然语言指令 */
  instruction: z.string().min(1, 'instruction 不能为空').max(2000),
  /**
   * 用户确认过的任务点坐标（局部米制，按下标对应 tasks）。
   *
   * 正常情况下任务坐标由「地名 → pois 表」查得；这里是**人确认过**的坐标：
   * 前端弹出「补充任务点」对话框后，用户在地图上点了位或手填经纬度，
   * 会连同该点的高度（z）一起回传。给了就以它为准，覆盖地名与模型给的坐标。
   * 都没给时会返回 422「未识别到真实地名」，让前端弹框补点。
   */
  locations: z
    .array(
      z.object({
        ...requirements.shape,
        x: z.number(),
        y: z.number(),
        /** 任务点高度 AGL（米）；前端按 10–120 m 真高带夹过 */
        z: z.number().min(0).max(1000).optional(),
        /** 用户给该点起的名字；LLM 没识别出任务时靠它补出任务名 */
        name: z.string().max(80).optional(),
        /**
         * 用户在弹框里确认/修改过的载荷（kg）。
         *
         * 弹框会回显 LLM 解析出的载荷（"送 7 公斤物资"→7），用户可改；
         * 给了就以它为准，覆盖模型解析值 —— 否则用户只能干看着，没法修正。
         */
        payload_weight: z.number().min(0).max(1000).optional(),
      }),
    )
    .optional(),
  /**
   * 是否代调 Python /tasks/allocate 并返回分配结果。
   * 默认 false：只做解析，返回可直接 POST 的报文。
   */
  execute: z.boolean().optional().default(false),
  /** execute=true 或只想固定算法时使用（默认自动使用 MPNN） */
  algorithm: z.enum(['auto', 'mpnn_hungarian', 'mpnn_multi', 'mpnn_greedy', 'hungarian', 'auction', 'de', 'cw']).optional(),
});

export type ParseRequestInput = z.infer<typeof ParseRequestDto>;
