// 空域模块 — 模型查询 + 规划编排

import { Module } from '@nestjs/common';
import { AirspaceController } from './airspace.controller';
import { AirspaceService } from './airspace.service';
import { AirspaceRepository } from './repositories/airspace.repo';

@Module({
  controllers: [AirspaceController],
  providers: [AirspaceService, AirspaceRepository],
  exports: [AirspaceService],
})
export class AirspaceModule {}
