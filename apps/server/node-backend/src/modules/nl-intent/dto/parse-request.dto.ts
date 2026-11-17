// NL 解析请求 DTO — Zod 校验

import { z } from 'zod';

export const ParseRequestDto = z.object({
  /** 用户自然语言指令 */
  instruction: z.string().min(1, 'instruction 不能为空').max(2000),
  /**
   * 任务坐标（局部米制）。自然语言里通常没有坐标，由前端点图或上游任务系统注入，
   * 按顺序对应 LLM 识别出的任务；数量不足的部分仍走 (0,0) 占位并告警。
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
