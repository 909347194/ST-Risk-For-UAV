#!/usr/bin/env node
/**
 * Node 后端 dev 启动器（替代 `nest start --watch`）。
 *
 * 为什么不用 nest start --watch：
 *  1. nest-cli.json 开了 deleteOutDir，启动先清空 dist；而 tsconfig 是 incremental，
 *     tsbuildinfo 落在 dist 外面，tsc 认为产物都是最新的 → 一个文件都不发 → dist 空，
 *     运行时报 `Cannot find module .../dist/main`。
 *  2. 就算发出了产物，`@/*` 路径别名在运行期没人改写，node 解析不到。
 *
 * 这里的流程：清干净 → 完整编译一次（含别名改写）→ 三路并行：
 *    tsc --watch（增量编译） + tsc-alias --watch（改写别名） + node --watch dist/main.js
 */
const { spawn, spawnSync } = require('child_process');
const fs = require('fs');
const path = require('path');

const root = path.join(__dirname, '..');
process.chdir(root);

const TSC = path.join(root, 'node_modules', 'typescript', 'bin', 'tsc');
const TSC_ALIAS = path.join(root, 'node_modules', 'tsc-alias', 'dist', 'bin', 'index.js');
const ALIAS_HOOK = path.join(root, 'scripts', 'alias-register.cjs');

const log = (msg) => console.log(`\x1b[36m[node-dev]\x1b[0m ${msg}`);

// ── 1. 删掉增量缓存（这一步是原来的病根），dist 不整体删 ─────────────
// 只删 tsbuildinfo：tsc 就会全量重发一遍产物，dist 里残留的旧文件也不影响运行；
// 整体 rm -rf dist 既没必要，又容易被安全策略/杀软拦住。
fs.rmSync(path.join(root, 'tsconfig.tsbuildinfo'), { force: true });

// ── 2. 先完整编译一次，保证 dist/main.js 存在再起 node --watch ──────
const runOnce = (bin, args, label) => {
  const r = spawnSync(process.execPath, [bin, ...args], { stdio: 'inherit' });
  if (r.status !== 0) {
    console.error(`\x1b[31m[node-dev]\x1b[0m ${label} 失败，退出码 ${r.status}`);
    process.exit(r.status ?? 1);
  }
};

log('首次编译中…');
runOnce(TSC, ['-p', 'tsconfig.json'], 'tsc');
runOnce(TSC_ALIAS, ['-p', 'tsconfig.json'], 'tsc-alias');
log('编译完成，启动中…（这段时间前端打过来会拿到 500，属正常）');

// ── 3. 三路并行 ──────────────────────────────────────────────
const children = [];
const launch = (label, args) => {
  const child = spawn(process.execPath, args, { stdio: 'inherit' });
  child.on('exit', (code, signal) => {
    if (signal) return;
    if (code) console.error(`\x1b[31m[node-dev]\x1b[0m ${label} 退出，退出码 ${code}`);
  });
  children.push(child);
  return child;
};

launch('tsc --watch', [TSC, '-p', 'tsconfig.json', '--watch', '--preserveWatchOutput']);
launch('tsc-alias --watch', [TSC_ALIAS, '-p', 'tsconfig.json', '--watch']);

// tsc-alias 启动时会把 dist 全量改写一遍，node --watch 会被这波写入反复重启。
// 等它安静下来再起 node，冷启动就只停一次、只打一遍 banner。
setTimeout(() => {
  launch('node --watch', [
    '--watch',
    '--watch-preserve-output',
    '--enable-source-maps',
    '--require',
    ALIAS_HOOK,
    path.join('dist', 'main.js'),
  ]);
  log('已启动：tsc watch + tsc-alias watch + node watch（Ctrl+C 退出）');
}, 1500);

let closing = false;
const shutdown = () => {
  if (closing) return;
  closing = true;
  for (const child of children) child.kill();
  setTimeout(() => process.exit(0), 200);
};
process.on('SIGINT', shutdown);
process.on('SIGTERM', shutdown);
process.on('exit', () => {
  for (const child of children) {
    if (!child.killed) child.kill();
  }
});
