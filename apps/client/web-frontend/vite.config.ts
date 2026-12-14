import { defineConfig, type Plugin, type ViteDevServer, type PreviewServer } from 'vite';
import vue from '@vitejs/plugin-vue';
import { resolve, join, extname, normalize } from 'node:path';
import {
  appendFileSync,
  cpSync,
  createReadStream,
  existsSync,
  mkdirSync,
  readFileSync,
  readdirSync,
  rmSync,
  statSync,
  writeFileSync,
} from 'node:fs';
import { randomBytes } from 'node:crypto';
import type { IncomingMessage, ServerResponse } from 'node:http';

const WEB_ROOT = __dirname;
const REPO_ROOT = resolve(WEB_ROOT, '../../..');

/** 对话工程落盘目录：<repo>/spaces/<hash>.uav */
const SPACES_DIR = resolve(REPO_ROOT, 'spaces');
/** 空域静态数据（Python 侧世界数据） */
const WORLDS_DIR = resolve(REPO_ROOT, 'apps/server/python-fastapi-backend/data/worlds');
/** Cesium 运行期资源 */
const CESIUM_DIR = resolve(WEB_ROOT, 'node_modules/cesium/Build/Cesium');

const MIME: Record<string, string> = {
  '.js': 'text/javascript; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.geojson': 'application/geo+json; charset=utf-8',
  '.png': 'image/png',
  '.jpg': 'image/jpeg',
  '.jpeg': 'image/jpeg',
  '.gif': 'image/gif',
  '.svg': 'image/svg+xml',
  '.wasm': 'application/wasm',
  '.glb': 'model/gltf-binary',
  '.gltf': 'model/gltf+json',
  '.bin': 'application/octet-stream',
  '.xml': 'application/xml; charset=utf-8',
  '.ktx2': 'image/ktx2',
  '.woff': 'font/woff',
  '.woff2': 'font/woff2',
  '.ttf': 'font/ttf',
};

function sendJson(res: ServerResponse, code: number, data: unknown) {
  res.statusCode = code;
  res.setHeader('Content-Type', 'application/json; charset=utf-8');
  res.setHeader('Cache-Control', 'no-store');
  res.end(JSON.stringify(data));
}

function sendFile(res: ServerResponse, root: string, relPath: string) {
  const safe = normalize(relPath).replace(/^([/\\])+/, '');
  const target = resolve(root, safe);
  if (!target.startsWith(root) || !existsSync(target) || !statSync(target).isFile()) {
    res.statusCode = 404;
    res.end('Not found');
    return;
  }
  res.setHeader('Content-Type', MIME[extname(target).toLowerCase()] ?? 'application/octet-stream');
  res.setHeader('Cache-Control', 'public, max-age=3600');
  createReadStream(target).pipe(res);
}

function readBody(req: IncomingMessage, limit = 16 * 1024 * 1024): Promise<string> {
  return new Promise((resolveBody, rejectBody) => {
    let size = 0;
    const chunks: Buffer[] = [];
    req.on('data', (chunk: Buffer) => {
      size += chunk.length;
      if (size > limit) {
        rejectBody(new Error('请求体过大'));
        req.destroy();
        return;
      }
      chunks.push(chunk);
    });
    req.on('end', () => resolveBody(Buffer.concat(chunks).toString('utf8')));
    req.on('error', rejectBody);
  });
}

const ID_RE = /^[a-f0-9]{12}$/;
const SPACE_FILES = new Set(['meta.json', 'state.json', 'messages.json', 'events.jsonl']);
const ROUTE_FILE_RE = /^routes\/[a-z0-9_-]{1,64}\.json$/i;

function spaceDir(id: string) {
  return join(SPACES_DIR, `${id}.uav`);
}

function readSpaceMeta(id: string) {
  const metaPath = join(spaceDir(id), 'meta.json');
  if (!existsSync(metaPath)) return null;
  try {
    return JSON.parse(readFileSync(metaPath, 'utf8')) as Record<string, unknown>;
  } catch {
    return null;
  }
}

function touchMeta(id: string, patch: Record<string, unknown> = {}) {
  const meta = readSpaceMeta(id);
  if (!meta) return;
  const next = { ...meta, ...patch, updatedAt: new Date().toISOString() };
  writeFileSync(join(spaceDir(id), 'meta.json'), JSON.stringify(next, null, 2), 'utf8');
}

function listSpaces() {
  if (!existsSync(SPACES_DIR)) return [];
  return readdirSync(SPACES_DIR)
    .filter((name) => name.endsWith('.uav'))
    .map((name) => {
      const id = name.slice(0, -4);
      const meta = readSpaceMeta(id);
      if (!meta) return null;
      let messageCount = 0;
      try {
        messageCount = (JSON.parse(readFileSync(join(SPACES_DIR, name, 'messages.json'), 'utf8')) as unknown[]).length;
      } catch {
        messageCount = 0;
      }
      return { ...meta, id, messageCount };
    })
    .filter(Boolean)
    .sort((a, b) => String(b!.updatedAt).localeCompare(String(a!.updatedAt)));
}

async function handleSpaceApi(req: IncomingMessage, res: ServerResponse): Promise<boolean> {
  const url = new URL(req.url ?? '/', 'http://localhost');
  const path = url.pathname;
  if (!path.startsWith('/__space/')) return false;

  if (path === '/__space/list' && req.method === 'GET') {
    sendJson(res, 200, { spaces: listSpaces() });
    return true;
  }

  if (path === '/__space/create' && req.method === 'POST') {
    mkdirSync(SPACES_DIR, { recursive: true });
    const raw = await readBody(req);
    let title = '新工程';
    try {
      const parsed = JSON.parse(raw || '{}') as { title?: string };
      if (parsed.title) title = String(parsed.title).slice(0, 60);
    } catch {
      /* 用默认标题 */
    }
    const id = randomBytes(6).toString('hex');
    const dir = spaceDir(id);
    mkdirSync(join(dir, 'routes'), { recursive: true });
    const now = new Date().toISOString();
    const meta = { id, title, createdAt: now, updatedAt: now };
    writeFileSync(join(dir, 'meta.json'), JSON.stringify(meta, null, 2), 'utf8');
    writeFileSync(join(dir, 'messages.json'), '[]', 'utf8');
    writeFileSync(join(dir, 'state.json'), '{}', 'utf8');
    writeFileSync(join(dir, 'events.jsonl'), '', 'utf8');
    sendJson(res, 200, { meta });
    return true;
  }

  if (path === '/__space/load' && req.method === 'GET') {
    const id = String(url.searchParams.get('id') ?? '');
    if (!ID_RE.test(id)) {
      sendJson(res, 400, { message: '工程 id 非法' });
      return true;
    }
    const meta = readSpaceMeta(id);
    if (!meta) {
      sendJson(res, 404, { message: '工程不存在' });
      return true;
    }
    const readOr = (file: string, fallback: string) => {
      try {
        return readFileSync(join(spaceDir(id), file), 'utf8');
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
          return JSON.parse(line);
        } catch {
          return null;
        }
      })
      .filter(Boolean);
    sendJson(res, 200, {
      meta,
      messages: JSON.parse(readOr('messages.json', '[]')),
      state: JSON.parse(readOr('state.json', '{}')),
      events,
      routes: existsSync(join(spaceDir(id), 'routes'))
        ? readdirSync(join(spaceDir(id), 'routes')).filter((f) => f.endsWith('.json'))
        : [],
    });
    return true;
  }

  if (path === '/__space/save' && req.method === 'POST') {
    const raw = await readBody(req);
    let payload: { id?: string; file?: string; content?: string; append?: boolean };
    try {
      payload = JSON.parse(raw) as typeof payload;
    } catch {
      sendJson(res, 400, { message: 'JSON 解析失败' });
      return true;
    }
    const id = String(payload.id ?? '');
    const file = String(payload.file ?? '');
    if (!ID_RE.test(id) || !existsSync(spaceDir(id))) {
      sendJson(res, 404, { message: '工程不存在' });
      return true;
    }
    if (!SPACE_FILES.has(file) && !ROUTE_FILE_RE.test(file)) {
      sendJson(res, 400, { message: '文件名不在白名单内' });
      return true;
    }
    const target = resolve(spaceDir(id), file);
    if (!target.startsWith(spaceDir(id))) {
      sendJson(res, 400, { message: '路径非法' });
      return true;
    }
    const content = String(payload.content ?? '');
    if (payload.append) appendFileSync(target, content, 'utf8');
    else writeFileSync(target, content, 'utf8');
    touchMeta(id, file === 'meta.json' ? (JSON.parse(content) as Record<string, unknown>) : {});
    sendJson(res, 200, { ok: true });
    return true;
  }

  if (path === '/__space/delete' && req.method === 'POST') {
    const raw = await readBody(req);
    let id = '';
    try {
      id = String((JSON.parse(raw || '{}') as { id?: string }).id ?? '');
    } catch {
      /* 交给下面的 id 校验 */
    }
    if (!ID_RE.test(id)) {
      sendJson(res, 400, { message: '工程 id 非法' });
      return true;
    }
    const dir = spaceDir(id);
    // 只允许删 spaces/ 下的 <id>.uav，id 已过白名单正则，目录名是拼出来的
    if (!existsSync(dir)) {
      sendJson(res, 404, { message: '工程不存在' });
      return true;
    }
    rmSync(dir, { recursive: true, force: true });
    sendJson(res, 200, { ok: true });
    return true;
  }

  sendJson(res, 404, { message: '未知接口' });
  return true;
}

function attachMiddlewares(middlewares: ViteDevServer['middlewares']) {
  middlewares.use(async (req, res, next) => {
    try {
      const url = req.url ?? '/';
      if (url.startsWith('/__space/')) {
        await handleSpaceApi(req, res);
        return;
      }
      if (url.startsWith('/worlds/')) {
        sendFile(res, WORLDS_DIR, url.slice('/worlds/'.length).split('?')[0]);
        return;
      }
      if (url.startsWith('/cesium/')) {
        sendFile(res, CESIUM_DIR, url.slice('/cesium/'.length).split('?')[0]);
        return;
      }
      next();
    } catch (err) {
      sendJson(res, 500, { message: err instanceof Error ? err.message : '服务端错误' });
    }
  });
}

/** 开发/预览都注入：Cesium 资源、空域静态数据、对话工程落盘 API */
function localServices(): Plugin {
  return {
    name: 'st-risk-local-services',
    configureServer(server) {
      attachMiddlewares(server.middlewares);
    },
    configurePreviewServer(server: PreviewServer) {
      attachMiddlewares(server.middlewares);
    },
  };
}

/** 构建时把 Cesium 运行期资源与空域数据复制进 dist，保证静态部署可用 */
function copyStatic(): Plugin {
  return {
    name: 'st-risk-copy-static',
    apply: 'build',
    closeBundle() {
      const dist = resolve(WEB_ROOT, 'dist');
      if (!existsSync(dist)) return;
      for (const [from, to] of [
        [CESIUM_DIR, join(dist, 'cesium')],
        [WORLDS_DIR, join(dist, 'worlds')],
      ]) {
        if (existsSync(from)) cpSync(from, to, { recursive: true });
      }
    },
  };
}

export default defineConfig({
  plugins: [vue(), localServices(), copyStatic()],
  resolve: {
    alias: {
      '@': resolve(__dirname, 'src'),
    },
  },
  server: {
    port: 5173,
    proxy: {
      '/api/v1': {
        target: 'http://localhost:3000',
        changeOrigin: true,
      },
      '/api/python': {
        target: 'http://localhost:8000',
        changeOrigin: true,
        rewrite: (path) => path.replace(/^\/api\/python/, '/api/v1'),
      },
    },
  },
});
