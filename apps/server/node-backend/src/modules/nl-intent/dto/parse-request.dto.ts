// NL 解析请求 DTO — Zod 校验

import { z } from 'zod';

export const ParseRequestDto = z.object({
  /** 用户自然语言指令 */
  instruction: z.string().min(1, 'instruction 不能为空').max(2000),
  /**
   * 备用坐标（局部米制）。正常情况下任务坐标由「地名 → pois 表」查得，
   * 这里只给两种场景兜底：① LLM 没识别出地名但前端点了图；② 用户直接给坐标。
   * 两者都没有时会返回 422「未识别到真实地名」。
   */
  locations: z
    .array(
      z.object({
        x: z.number(),
        y: z.number(),
        z: z.number().optional(),
      }),
    )
    .optional(),
  /**
   * 是否代调 Python /tasks/allocate 并返回分配结果。
   * 默认 false：只做解析，返回可直接 POST 的报文。
   */
  execute: z.boolean().optional().default(false),
  /** execute=true 或只想固定算法时使用（hungarian | auction | de | cw） */
  algorithm: z.enum(['hungarian', 'auction', 'de', 'cw']).optional(),
});

export type ParseRequestInput = z.infer<typeof ParseRequestDto>;
