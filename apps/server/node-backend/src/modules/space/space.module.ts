// 对话工程（spaces）落盘模块 — 生产容器代替 Vite dev 中间件

import { Module } from '@nestjs/common';
import { SpaceController } from './space.controller';

@Module({
  controllers: [SpaceController],
})
export class SpaceModule {}
