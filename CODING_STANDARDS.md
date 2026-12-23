# CODING_STANDARDS.md

供 `code-review` 的 Standards 轴读取，规则源自 [AGENTS.md](./AGENTS.md) 与 `docs/TECH.md`。

## 1. 注释与改动范围

- **中文注释**：简洁说明「为什么」；文件头、关键函数与核心逻辑均需注释，避免复述代码。
- **最小范围与零死代码**：只改任务所需最小范围；替换方案时同步清理旧代码、样式与过期文档，不留死代码。
- **文档同步**：行为变更须同步更新 `docs/`。

## 2. 架构与产品硬约束

- **零前端构建链**：不引入前端框架、组件库或 Node 构建；界面仅由 `server/app/site.py` 生成的静态站承担。
- **报告契约一致**：报告不读源码，正文禁止出现源码片段、源码路径与行号；结构定义在 `server/app/agents/prompts.py` 与校验逻辑 `server/app/agents/runner.py` 是同一契约，改一处须同改两处。
- **数据安全**：仓库列表只增不删，删除报告仅由用户手动触发；改数据库 schema 或清理前必须先备份 `data/`（含 `data/app.db`）。
- **部署通路**：生产部署统一走 `bash scripts/deploy.sh`，不要跳过备份与健康检查步骤。

## 3. 测试规范

- **禁止引入 mock 框架**：测试使用真实调用；外部 HTTP 统一通过 `httpx.MockTransport` 模拟。
- **离线可跑**：默认 pytest 不得依赖真实 LLM / GitHub Token 或私有服务（依赖外部环境的用例须显式 `skipif` 保护）。
- **深模块原则**：穿过模块窄接口（seam）验证外部行为与契约，避免耦合私有实现细节。

## 4. 安全底线

- 严禁读取、打印或提交 `.env` 与任何 API Key / Token。
- 避免将未转义外部内容直接注入报告站 HTML。
