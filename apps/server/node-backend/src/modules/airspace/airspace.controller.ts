// 空域 Controller — 模型查询 + 基于空域模型的航线规划

import { BadRequestException, Body, Controller, Get, Param, Post, Query } from '@nestjs/common';
import { ZodValidationPipe } from '@/shared';
import { AirspaceService } from './airspace.service';
import { AirspacePlanDto, type AirspacePlanInput } from './dto/airspace-plan.dto';

@Controller('airspace')
export class AirspaceController {
  constructor(private readonly airspaceService: AirspaceService) {}

  @Get('models')
  listModels() {
    return this.airspaceService.listModels();
  }

  @Get('models/:modelId')
  getModel(@Param('modelId') modelId: string) {
    return this.airspaceService.getModel(modelId);
  }

  @Get('models/:modelId/clearance')
  clearance(
    @Param('modelId') modelId: string,
    @Query('lon') lon: string,
    @Query('lat') lat: string,
  ) {
    const lonNum = Number(lon);
    const latNum = Number(lat);
    if (!Number.isFinite(lonNum) || !Number.isFinite(latNum)) {
      throw new BadRequestException('lon / lat 必须是数值');
    }
    return this.airspaceService.clearance(modelId, lonNum, latNum);
  }

  @Post('plan')
  plan(@Body(new ZodValidationPipe(AirspacePlanDto)) body: AirspacePlanInput) {
    return this.airspaceService.plan(body);
  }
}
