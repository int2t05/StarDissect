# AGENTS.md — StarDissect

自托管的 GitHub Star 导读工具：为每个仓库生成一份讲原理的中文报告，前端只展示报告。跨仓库协作、PR 与审查规范见 `../AGENTS.md` 与 [CODING_STANDARDS.md](./CODING_STANDARDS.md)。

## 结构与命令

- `server/app/` 后端（见 `docs/TECH.md`）；`test/` 离线 pytest；`docs/` PRD · TECH · UIUX · TODO；`scripts/deploy.sh` 部署
- 测试：`uv run --project server pytest`
- 本地启动：`uv run --project server python -m uvicorn app.main:app --app-dir server --port 8000`
- 重建报告站：`STARDISSECT_SITE_REBUILD=1 PYTHONPATH=server server/.venv/bin/python -c "from app.site import rebuild_now; rebuild_now()"`
- 部署：服务器 `/home/int2t/Projects/StarDissect` 由用户级 `sync-repos.timer` 每 10 分钟自动拉取 `origin/main`（备份 `data/app.db` → 重建报告站 → 重启 `stardissect` → `/healthz`）；需立即部署时再跑 `bash scripts/deploy.sh`。

## 本仓硬约束

- 不引入前端框架、组件库或 Node 构建；界面只有 `site.py` 生成的静态站。
- 不主动删除数据：仓库列表只增不删（按 `GITHUB_STAR_LIST` 过滤），删除报告由用户手动触发。
- **报告不读源码**：正文不出现源码片段、源码路径或行号；报告结构在 `agents/prompts.py` 与 `agents/runner.py`（结构校验）两处是同一契约，改一处同改两处。
- **测试无 mock 框架**：测试用真实调用；HTTP 用 `httpx.MockTransport`。
- **数据备份**：改 schema 或执行任何数据清理前，先备份 `data/`（如 `data/app.db`）。
- 注释用简洁中文，改行为同步 `docs/`。
