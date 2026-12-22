// 应用根模块
// 2026-10-28：旧 AgentModule（agent.controller TODO 占位）已拆除，调度入口 = DispatchModule
// （POST /api/v1/dispatch + SSE 推流）；空域规划/自然语言意图走 AirspaceModule / NlIntentModule。

import { Module } from '@nestjs/common';
import { AirspaceModule, CommonModule, NlIntentModule, SpaceModule } from '@/modules';
import { ClientsModule } from '@/clients';
import { DispatchModule } from '@/api/dispatch.module';

@Module({
  imports: [
    ClientsModule,
    CommonModule,
    AirspaceModule,
    NlIntentModule,
    SpaceModule,
    DispatchModule,
  ],
})
export class AppModule {}
