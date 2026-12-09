# 星剖 StarDissect

[English](README.md) | 简体中文

[![Python](https://img.shields.io/badge/Python-3.13+-3776AB?style=flat-square&logo=python&logoColor=white)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/License-MIT-green?style=flat-square)](LICENSE)

自托管的 GitHub Star 深度解析工具：自动同步并分类 star 收藏，由实现 agent 深读源码，生成证据可溯源的中文精读报告。

把「收藏即遗忘」变成「精读产出」—— 每条结论归属五类证据之一（源码事实 / 作者说明 / 分析推断 / 外部背景 / 未知冲突），源码事实锚定 `路径:行号` 与生成时的代码快照，可点开核对。

## 功能特性

- **自动同步**：star 列表定时/手动同步，fork 与 archive 自动过滤；取消收藏仅标记不删数据
- **智能分类**：七类主类型（应用/框架/CLI/教程/清单/论文/混合），输出判定理由与高/中/低置信；深读可修正分类，人工锁定不可被覆盖
- **领域归类**：自建大方向类别（如 前端/后端/AI），一仓库可归多类；筛选条/管理面板/详情归类一体，与主类型和标签相互独立
- **分析队列**：自动推进可干预（暂停/优先级/取消/重试），agent 受轮次上限与任务时限双重约束，重启后任务状态完整恢复
- **证据化报告**：通用骨架+类型化模块的中文精读报告；目录锚点、代码高亮、本地搜索、排版校验、Markdown 导出、RSS 订阅（`/reports/` 为纯 Python 构建的静态阅读站）
- **知识点沉淀**：带证据引用的知识点独立条目，随报告版本保存，支持全文检索
- **舒适阅读**：三档行宽/字号/行高/明暗主题，跨设备进度恢复（高水位防回退），键盘导航
- **全文检索**：报告/知识点/仓库元信息三域中文检索，按「报告>章节」分组命中

## 架构总览

```mermaid
flowchart LR
  A["GitHub Star"] -->|定时+手动| B["仓库库"]
  B --> C{"自动分类·置信三档"}
  C --> D["自动队列·轮次/时限约束"]
  D --> E["分析 agent·深读源码"]
  E --> F["报告+知识点·版本只增不覆"]
  F --> G["阅读中心"] & H["/reports/ 静态站"] & I["Markdown 导出"] & J["RSS 订阅源"]
```

模块化单体：FastAPI + SQLite（WAL+FTS5）+ `pydantic-ai` 分析 agent + Vue 3 前端 + 纯 Python 静态报告站生成器（`server/app/site.py`）。设计决策全部记录于 [docs/design/adr/](docs/design/adr/)。

## 快速开始

依赖：Python 3.13+ 与 [uv](https://docs.astral.sh/uv/)、Node 20+、`git`。

```bash
# 1. 配置密钥（不入库；.env 已被 .gitignore 排除）
cp .env.example .env   # 填入 GITHUB_TOKEN / AI_* / 搜索 key

# 2. 构建 Vue 3 前端（/reports/ 静态站由后端 Python 自动构建，无需单独构建）
cd web && npm install && npm run build && cd ..

# 3. 启动（仓库根运行；数据落 data/）
uv run --project server python -m uvicorn app.main:app --app-dir server --port 8000

# 4. 打开 http://127.0.0.1:8000 →「系统设置」核对配置 →「立即同步」
```

同步完成后仓库自动入队分析；新报告出现在「阅读中心」、报告站 `/reports/` 与 `/rss.xml`。

## 测试

```bash
uv run --project server pytest
cd web && npm run build
```

## 文档地图

| 文档 | 内容 |
| ---- | ---- |
| [docs/PRD.md](docs/PRD.md) | 项目级需求视图（目标/流程/边界） |
| [docs/v1.0/prd.md](docs/v1.0/prd.md) | v1.0 详细规格（用户故事/验收准则/审计项） |
| [docs/TECH.md](docs/TECH.md) | 架构总览与决策索引 |
| [docs/design/adr/](docs/design/adr/) | 架构决策记录 |
| [docs/uiux/UIUX.md](docs/uiux/UIUX.md) | 界面设计定稿（tokens/排版/交互） |
| [docs/audit/](docs/audit/) | 纯净性与一致性审计报告 |

## Linux 服务部署

```bash
git clone https://github.com/int2t05/StarDissect.git ~/apps/StarDissect
cd ~/apps/StarDissect && cp .env.example .env
(cd server && uv sync) && (cd web && npm install && npm run build)

mkdir -p ~/.config/systemd/user && cat > ~/.config/systemd/user/stardissect.service <<'UNIT'
[Unit]
Description=StarDissect
After=network-online.target

[Service]
Type=simple
WorkingDirectory=%h/apps/StarDissect
ExecStart=%h/apps/StarDissect/server/.venv/bin/python -m uvicorn app.main:app --app-dir server --host 0.0.0.0 --port 8000
Restart=on-failure
RestartSec=5

[Install]
WantedBy=default.target
UNIT

systemctl --user daemon-reload && systemctl --user enable --now stardissect
loginctl enable-linger $USER
```

## License

[MIT](LICENSE)
