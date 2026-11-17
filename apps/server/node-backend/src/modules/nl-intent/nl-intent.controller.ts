// NL Intent Controller — POST /api/v1/nl/parse, GET /api/v1/nl/health

import { Body, Controller, Get, HttpCode, HttpException, Post } from '@nestjs/common';
import { ZodValidationPipe } from '@/shared';
import { ParseRequestDto, type ParseRequestInput } from './dto/parse-request.dto';
import {
  LlmError,
  LlmInvalidOutputError,
  LlmTimeoutError,
  NlIntentService,
} from './nl-intent.service';

@Controller('nl')
export class NlIntentController {
  constructor(private readonly service: NlIntentService) {}

  @Post('parse')
  @HttpCode(200)
  async parse(@Body(new ZodValidationPipe(ParseRequestDto)) body: ParseRequestInput) {
    try {
      return await this.service.parse(body.instruction, {
        execute: body.execute,
        algorithm: body.algorithm,
        locations: body.locations,
      });
    } catch (err) {
      if (err instanceof LlmTimeoutError) {
        throw new HttpException({ message: err.message }, 504);
      }
      if (err instanceof LlmInvalidOutputError) {
        throw new HttpException({ message: err.message }, 422);
      }
      if (err instanceof LlmError) {
        throw new HttpException({ message: err.message }, 502);
      }
      throw err;
    }
  }

  @Get('health')
  health() {
    return this.service.health();
  }
}
