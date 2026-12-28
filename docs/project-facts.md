# 工程事实（脚本生成，勿手改）

由 `node scripts/gen_facts.mjs` 生成；`--check` 模式会在数字不一致时失败。

| 项 | 数值 | 计数方式 |
| --- | --- | --- |
| 数据表 | 141 | `backend/app/models` 的 `__tablename__` |
| 后端接口 | 297 | `backend/app/api/routes` 的路由装饰器 |
| 租户端页面 | 26 | `web/src/views/*.vue` |
| 业务路由 | 26 | `web/src/router/index.ts` 的 `name:` |
| 共享构件 | 40 | `design/ui/*.vue` |
| 前端测试文件 | 59 | `web/src/**/*.spec.ts` |
| 前端用例 | 194 | 上述文件里的 `it()` / `test()` |
| 运营台页面 | 7 | `ops-web/src/**/*.vue` |
