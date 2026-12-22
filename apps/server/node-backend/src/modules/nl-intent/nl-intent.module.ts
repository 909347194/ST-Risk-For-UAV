// NL Intent Module — 自然语言 → Python /tasks/allocate 报文

import { Module } from '@nestjs/common';
import { PiAiFactory } from './llm/pi-ai.factory';
import { NlIntentController } from './nl-intent.controller';
import { NlIntentService } from './nl-intent.service';
import { ResourceRepo } from './repositories/resource.repo';
import { PoiRepo } from './repositories/poi.repo';
import { TaskRepo } from './repositories/task.repo';

@Module({
  controllers: [NlIntentController],
  providers: [NlIntentService, PiAiFactory, ResourceRepo, PoiRepo, TaskRepo],
  exports: [NlIntentService],
})
export class NlIntentModule {}
