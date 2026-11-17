// 外部服务客户端模块 — 全局导出，供各业务模块注入
//
// 之前 PythonBackendClient 只在 AppModule 里 provide + export，而 AgentModule
// 没有（也不能，会循环）import AppModule，导致 AgentService 注入失败、应用
// 根本起不来。改成 @Global() 模块后，任何模块都能直接注入。

import { Global, Module } from '@nestjs/common';
import { PythonBackendClient } from './python-backend';

@Global()
@Module({
  providers: [
    {
      // 用工厂而非类本身：构造函数参数是 TS interface（编译成 Object），
      // 直接 provide 类会让 Nest 试图注入 Object 而报 UnknownDependencies。
      provide: PythonBackendClient,
      useFactory: () => new PythonBackendClient(),
    },
  ],
  exports: [PythonBackendClient],
})
export class ClientsModule {}
