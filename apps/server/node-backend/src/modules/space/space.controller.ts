// 对话工程（spaces）落盘 API — 生产环境替代前端 Vite dev/preview 中间件
//
// 前端 `src/modules/workspace/lib/space.ts` 固定请求 `/__space/*`；
// 开发态由 vite.config.ts 的本地插件处理，容器部署后由 Nginx 把 `/__space/`
// 重写到 `/api/v1/__space/` 交给本控制器，目录结构完全保持：
//   <SPACES_DIR>/<id>.uav/{meta.json,messages.json,state.json,events.jsonl,routes/*.json}
//
// 与 dev 版行为保持一致的字段/校验（id 12 位 hex、文件名白名单、路由名白名单、路径穿越防护）。

import {
  BadRequestException,
  Body,
  Controller,
  Get,
  NotFoundException,
  Post,
  Query,
} from '@nestjs/common';
import { randomBytes } from 'node:crypto';
import {
  appendFileSync,
  existsSync,
  mkdirSync,
  readFileSync,
  readdirSync,
  rmSync,
  writeFileSync,
} from 'node:fs';
import { join, resolve } from 'node:path';

const ID_RE = /^[a-f0-9]{12}$/;
const SPACE_FILES = new Set(['meta.json', 'state.json', 'messages.json', 'events.jsonl']);
const ROUTE_FILE_RE = /^routes\/[a-z0-9_-]{1,64}\.json$/i;

type SpaceMeta = {
  id: string;
  title: string;
  createdAt: string;
  updatedAt: string;
  [key: string]: unknown;
};

@Controller('__space')
export class SpaceController {
  private readonly root = resolve(
    process.env.SPACES_DIR || join(process.cwd(), 'spaces'),
  );

  private spaceDir(id: string): string {
    return join(this.root, `${id}.uav`);
  }

  private readMeta(id: string): SpaceMeta | null {
    const metaPath = join(this.spaceDir(id), 'meta.json');
    if (!existsSync(metaPath)) return null;
    try {
      return JSON.parse(readFileSync(metaPath, 'utf8')) as SpaceMeta;
    } catch {
      return null;
    }
  }

  private touchMeta(id: string, patch: Record<string, unknown> = {}): void {
    const meta = this.readMeta(id);
    if (!meta) return;
    const next = { ...meta, ...patch, updatedAt: new Date().toISOString() };
    writeFileSync(join(this.spaceDir(id), 'meta.json'), JSON.stringify(next, null, 2), 'utf8');
  }

  private requireId(raw: unknown): string {
    const id = typeof raw === 'string' ? raw : '';
    if (!ID_RE.test(id)) throw new BadRequestException('工程 id 非法');
    return id;
  }

  @Get('list')
  list() {
    if (!existsSync(this.root)) return { spaces: [] };
    const spaces = readdirSync(this.root)
      .filter((name) => name.endsWith('.uav'))
      .map((name) => {
        const id = name.slice(0, -4);
        if (!ID_RE.test(id)) return null;
        const meta = this.readMeta(id);
        if (!meta) return null;
        let messageCount = 0;
        try {
          const parsed = JSON.parse(
            readFileSync(join(this.spaceDir(id), 'messages.json'), 'utf8'),
          ) as unknown;
          messageCount = Array.isArray(parsed) ? parsed.length : 0;
        } catch {
          messageCount = 0;
        }
        return { ...meta, id, messageCount };
      })
      .filter(Boolean)
      .sort((a, b) => String(b!.updatedAt).localeCompare(String(a!.updatedAt)));
    return { spaces };
  }

  @Post('create')
  create(@Body() body: { title?: string } = {}) {
    const title = String(body?.title ?? '新工程').slice(0, 60) || '新工程';
    mkdirSync(this.root, { recursive: true });
    const id = randomBytes(6).toString('hex');
    const dir = this.spaceDir(id);
    mkdirSync(join(dir, 'routes'), { recursive: true });
    const now = new Date().toISOString();
    const meta: SpaceMeta = { id, title, createdAt: now, updatedAt: now };
    writeFileSync(join(dir, 'meta.json'), JSON.stringify(meta, null, 2), 'utf8');
    writeFileSync(join(dir, 'messages.json'), '[]', 'utf8');
    writeFileSync(join(dir, 'state.json'), '{}', 'utf8');
    writeFileSync(join(dir, 'events.jsonl'), '', 'utf8');
    return { meta };
  }

  @Get('load')
  load(@Query('id') rawId: string) {
    const id = this.requireId(rawId);
    const meta = this.readMeta(id);
    if (!meta) throw new NotFoundException('工程不存在');
    const dir = this.spaceDir(id);
    const readOr = (file: string, fallback: string): string => {
      try {
        return readFileSync(join(dir, file), 'utf8');
      } catch {
        return fallback;
      }
    };
    const events = readOr('events.jsonl', '')
      .split('\n')
      .filter(Boolean)
      .slice(-200)
      .map((line) => {
        try {
          return JSON.parse(line) as unknown;
        } catch {
          return null;
        }
      })
      .filter(Boolean);
    return {
      meta,
      messages: JSON.parse(readOr('messages.json', '[]')),
      state: JSON.parse(readOr('state.json', '{}')),
      events,
      routes: existsSync(join(dir, 'routes'))
        ? readdirSync(join(dir, 'routes')).filter((f) => f.endsWith('.json'))
        : [],
    };
  }

  @Post('save')
  save(
    @Body()
    body: { id?: string; file?: string; content?: unknown; append?: boolean } = {},
  ) {
    const id = this.requireId(body.id);
    const file = String(body.file ?? '');
    const dir = this.spaceDir(id);
    if (!existsSync(dir)) throw new NotFoundException('工程不存在');
    if (!SPACE_FILES.has(file) && !ROUTE_FILE_RE.test(file)) {
      throw new BadRequestException('文件名不在白名单内');
    }
    const target = resolve(dir, file);
    if (!target.startsWith(dir)) throw new BadRequestException('路径非法');
    const content = String(body.content ?? '');
    if (body.append) appendFileSync(target, content, 'utf8');
    else writeFileSync(target, content, 'utf8');
    if (file === 'meta.json') {
      try {
        this.touchMeta(id, JSON.parse(content) as Record<string, unknown>);
      } catch {
        this.touchMeta(id);
      }
    } else {
      this.touchMeta(id);
    }
    return { ok: true };
  }

  @Post('delete')
  remove(@Body() body: { id?: string } = {}) {
    const id = this.requireId(body?.id);
    const dir = this.spaceDir(id);
    if (!existsSync(dir)) throw new NotFoundException('工程不存在');
    rmSync(dir, { recursive: true, force: true });
    return { ok: true };
  }
}
