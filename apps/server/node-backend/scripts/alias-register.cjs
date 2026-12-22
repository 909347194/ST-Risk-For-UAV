/**
 * 运行期解析 `@/*` 别名（只在 dev 启动器里挂，生产构建由 tsc-alias 改写）。
 *
 * 典型竞态：tsc 刚写出新文件、tsc-alias 还没改写完，node --watch 抢先重启，
 * 这时 require('@/clients') 会解析失败。挂上这个钩子，别名直接指到 dist/ 下，
 * 即便改写没跟上也不会崩。
 */
const path = require('path');
const Module = require('module');

const DIST = path.join(__dirname, '..', 'dist');
const origResolveFilename = Module._resolveFilename;

Module._resolveFilename = function (request, ...rest) {
  if (typeof request === 'string' && request.startsWith('@/')) {
    return origResolveFilename.call(this, path.join(DIST, request.slice(2)), ...rest);
  }
  return origResolveFilename.call(this, request, ...rest);
};
