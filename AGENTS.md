# AGENTS.md

自托管的 GitHub Star 导读工具:为每个仓库生成一份讲原理的中文报告,前端只展示报告。

## 结构

- `server/app/` 后端,目录说明见 `docs/TECH.md`
- `test/` pytest
- `docs/` PRD · TECH · UIUX · TODO
- `scripts/deploy.sh` 部署

## 命令

- 测试:`uv run --project server pytest`
- 本地启动:`uv run --project server python -m uvicorn app.main:app --app-dir server --port 8000`
- 重建报告站:`STARDISSECT_SITE_REBUILD=1 PYTHONPATH=server server/.venv/bin/python -c "from app.site import rebuild_now; rebuild_now()"`

## 约定

- 注释用简洁中文,写清为什么;文件头、函数、核心逻辑都要有。
- 改动保持最小范围;换方案时把旧代码、样式、文档一并清掉,不留死代码。
- 不引入前端框架、组件库或 Node 构建;界面只有 `site.py` 生成的静态站。
- 不主动删除数据:仓库列表只增不删,删除报告由用户手动触发。
- 报告结构与依据块语法在 `agents/prompts.py`、`agents/runner.py`、`render/pipeline.py` 三处是同一契约,改一处要同改三处。
- 测试用真实调用;HTTP 用 `httpx.MockTransport`,不引入 mock 框架。
- 不提交密钥;`.env` 不入库。
- 改行为要同步 `docs/`。
