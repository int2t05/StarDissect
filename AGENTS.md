# AGENTS.md

自托管的 GitHub Star 导读工具：为每个仓库生成一份讲原理的中文报告，前端只展示报告。

## 结构

- `server/app/` 后端，目录说明见 `docs/TECH.md`
- `test/` pytest（离线可跑，不需要真实 LLM / GitHub Token）
- `docs/` PRD · TECH · UIUX · TODO
- `scripts/deploy.sh` 部署
- `.github/workflows/` CI（`ci.yml`）与热点深模块只读周报（`deep-module-audit.yml`）

## 命令

- 测试：`uv run --project server pytest`
- 本地启动：`uv run --project server python -m uvicorn app.main:app --app-dir server --port 8000`
- 重建报告站：`STARDISSECT_SITE_REBUILD=1 PYTHONPATH=server server/.venv/bin/python -c "from app.site import rebuild_now; rebuild_now()"`
- 部署：`bash scripts/deploy.sh`（推送 `origin/main` → 服务器拉取 → 备份 `data/app.db` → 重建报告站 → 重启 `stardissect` → `/healthz` 健康检查）

## 协作与角色分工

- **主 agent（协调与决策）**：负责拆解 Issue/Spec、派单、汇总验证证据与 PR 合入/清理；不亲自承担大段实现。
- **开发 agent**：优先 `Codex CLI`（固定 `-s workspace-write`，禁用已废弃的 `--full-auto`），其次主 agent 开发子代理；负责实现、根因修复与测试。沙箱内无法跑命令时交回主 agent/测试代理在沙箱外执行。
- **审查与测试 agent**：优先主 agent 独立子代理，其次 `Codex CLI`；负责独立双轴 `code-review`（Standards 轴对照 [CODING_STANDARDS.md](./CODING_STANDARDS.md)，Spec 轴对照关联 Issue）与全量 pytest 验证。
- **深模块测试原则（Deep Modules）**：新增测试只穿过模块的窄接口（seam）验证外部行为与契约，避免复述内部实现细节或脆弱断言；重构前优先识别可收拢的浅模块。
- **分支与 PR**：临时分支一律以 `main` 为目标分支提正式 PR，严禁直推 `main` 或强推；合入前须由独立代理完成双轴 `code-review` 并回写 PR 正文勾选状态。

## 自动合入与清理规范

- **可自动合入条件（四项门禁全过）**：
  1. CI（`.github/workflows/ci.yml`）与本地 `uv run --project server pytest` 全绿；
  2. 涉及报告站/API 行为的改动已完成对应输出或接口契约验证；
  3. 已完成独立双轴 `code-review` 且无未解决阻塞项；
  4. **不含**报告结构契约、数据库 schema 或数据删除边界的破坏性变更。
  任一未过则暂停合入并交人工确认。
- **合入后自动清理**：`gh pr merge --delete-branch` → `git fetch --prune origin` → `git branch -d <本地临时分支>` → `git pull --ff-only origin main` → 清理临时工作树（`git worktree prune`）。

## 约定与硬约束

- 注释用简洁中文，写清为什么；文件头、函数、核心逻辑都要有。
- 改动保持最小范围；换方案时把旧代码、样式、文档一并清掉，不留死代码。
- 不引入前端框架、组件库或 Node 构建；界面只有 `site.py` 生成的静态站。
- 不主动删除数据：仓库列表只增不删，删除报告由用户手动触发。
- **报告不读源码**：正文不出现源码片段、源码路径或行号；报告结构在 `agents/prompts.py` 与 `agents/runner.py`（结构校验）两处是同一契约，改一处要同改两处。
- **测试无 mock 框架**：测试用真实调用；HTTP 用 `httpx.MockTransport`，不引入 mock 框架。
- **数据备份**：改 schema 或执行任何数据清理前，必须先备份 `data/`（如 `data/app.db`）；部署统一走 `bash scripts/deploy.sh`。
- **敏感信息**：严禁读取、打印或提交密钥与 `.env`。
- 改行为要同步 `docs/`。
