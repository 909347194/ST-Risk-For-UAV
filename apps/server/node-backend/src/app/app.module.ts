// 应用根模块

import { Module } from '@nestjs/common';
import { AgentModule, AirspaceModule, CommonModule, NlIntentModule } from '@/modules';
import { ClientsModule } from '@/clients';

@Module({
  imports: [ClientsModule, CommonModule, AgentModule, AirspaceModule, NlIntentModule],
})
export class AppModule {}
