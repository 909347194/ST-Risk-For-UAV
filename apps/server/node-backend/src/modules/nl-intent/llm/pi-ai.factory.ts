// pi-ai 工厂 — 根据环境变量构造统一 LLM 客户端
//
// pi-ai 是 ESM-only，本工程是 CommonJS，因此经 importEsm 用原生 import() 加载。
// 默认 DeepSeek；provider/model/base_url 全部 env 可配，换 openai / anthropic /
// google / openrouter / 本地 vLLM 只需改环境变量。

import { Injectable, Logger } from '@nestjs/common';
// 只取类型：运行时的 provider 注册表在 ESM 子路径里，走 importEsm 的字符串形式。
import type { Model, Context, AssistantMessage } from '@earendil-works/pi-ai';
import { importEsm } from './esm';

export interface LlmConfig {
  provider: string;
  modelId: string;
  timeoutMs: number;
  apiKey: string | undefined;
}

export function readLlmConfig(): LlmConfig {
  return {
    provider: process.env.NL_AGENT_PROVIDER || 'deepseek',
    modelId: process.env.NL_AGENT_MODEL || 'deepseek-flash',
    timeoutMs: Number(process.env.NL_AGENT_TIMEOUT_MS || 20000),
    apiKey:
      process.env.NL_AGENT_API_KEY ||
      process.env.DEEPSEEK_API_KEY ||
      process.env.OPENAI_API_KEY,
  };
}

@Injectable()
export class PiAiFactory {
  private readonly logger = new Logger(PiAiFactory.name);
  private modelsPromise: Promise<any> | null = null;
  private readonly config = readLlmConfig();

  private getModels() {
    if (!this.modelsPromise) {
      this.modelsPromise = (async () => {
        const { builtinModels } = await importEsm<{ builtinModels: () => unknown }>(
          '@earendil-works/pi-ai/providers/all',
        );
        return builtinModels();
      })();
      this.modelsPromise.catch(() => {
        this.modelsPromise = null;
      });
    }
    return this.modelsPromise;
  }

  async getModel(): Promise<Model<any>> {
    const models = await this.getModels();
    const model = models.getModel(this.config.provider, this.config.modelId);
    if (!model) {
      throw new Error(
        `pi-ai 未注册 provider=${this.config.provider} model=${this.config.modelId}，` +
          `检查 NL_AGENT_PROVIDER / NL_AGENT_MODEL`,
      );
    }
    return model;
  }

  /** 调一次补全；超时/中止统一抛错，由上层映射成 504 */
  async complete(context: Context): Promise<AssistantMessage> {
    const [models, model] = await Promise.all([this.getModels(), this.getModel()]);
    return models.complete(model, context, {
      signal: AbortSignal.timeout(this.config.timeoutMs),
    });
  }

  describe() {
    return {
      provider: this.config.provider,
      model: this.config.modelId,
      timeoutMs: this.config.timeoutMs,
      apiKeyConfigured: Boolean(this.config.apiKey),
    };
  }

  get timeoutMs() {
    return this.config.timeoutMs;
  }
}
