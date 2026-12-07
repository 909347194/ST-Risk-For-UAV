// ESM 互操作 —— 加载 ESM-only 包（pi-ai / typebox）
//
// 本工程编译目标是 CommonJS，而 tsc 会把 `await import('x')` 降级成
// `Promise.resolve().then(() => require('x'))`。pi-ai 的 exports 映射里只有
// "import" 条件、没有 "require"，降级后的 require 会在运行时抛
// ERR_PACKAGE_PATH_NOT_EXPORTED。
//
// 用 new Function 取到原生的动态 import，绕开 tsc 的降级，让 Node 走 ESM 加载器。

const nativeImport = new Function('specifier', 'return import(specifier)') as (
  specifier: string,
) => Promise<unknown>;

export function importEsm<T>(specifier: string): Promise<T> {
  return nativeImport(specifier) as Promise<T>;
}
