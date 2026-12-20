# TECH — StarDissect 星剖

## 架构

单进程 FastAPI + SQLite(WAL + FTS5)+ pydantic-ai 分析 agent + 纯 Python 静态报告站。没有前端框架,没有 Node 构建。

```mermaid
flowchart TB
  subgraph browser[浏览器]
    SITE["报告站 /reports·静态页"]
  end
  subgraph app[单进程 FastAPI]
    API[REST API]
    REFRESH[列表刷新]
    QUEUE[任务队列]
    AGENT[分析 agent]
    RENDER[Markdown 渲染]
    SEARCH[全文检索]
  end
  DB[(SQLite)]
  GH[GitHub API]
  AT[auto-trend 静态站]
  LLM[LLM]

  SITE <--> API
  API --> DB
  API --> REFRESH
  REFRESH --> GH
  REFRESH --> AT
  REFRESH --> QUEUE
  QUEUE --> AGENT
  AGENT --> GH
  AGENT --> LLM
  AGENT --> RENDER
  RENDER --> DB
  SEARCH --> DB
```

## 目录

```text
server/app/
  main.py            应用装配:路由、报告站挂载、定时刷新、队列循环
  config.py          路径与运行参数;.env 加载
  db.py              schema、去重入列、删除路径、存量库兼容
  net.py             外部请求的统一重试(传输层错误退避重试)
  refresh.py         刷新列表:star ∪ Trending → 补排缺报告的仓库
  sync/syncer.py     star 拉取(全量 /user/starred 或指定 Star List)与入列
  sync/trending.py   auto-trend 抓取、解析、入列(不查 GitHub API)
  tasks/queue.py     任务队列(失败自动重排)
  agents/            prompts.py 提示词 · tools.py 仓库快照与工具 · runner.py 执行与落库 · websearch.py 检索降级链
  render/            pipeline.py Markdown→HTML、围栏与 Mermaid 整形、章节锚点 · validator.py 中文排版校验
  search/indexer.py  jieba 预分词 + FTS5,报告章节与仓库两域
  site.py            报告站整树构建
  site_assets/       tokens.css · shell.css · site.css · app.js · favicon.svg · vendor/mermaid.min.js
test/                pytest(真实调用,无 mock)
scripts/deploy.sh    推送 → 服务器拉取 → 备份数据库 → 重建报告站 → 重启
docs/                PRD · TECH · UIUX · TODO
```

## 数据

| 表 | 作用 |
| -- | ---- |
| `repos` | 仓库列表(`github_id` 与仓库名唯一) |
| `tasks` | 分析任务:排队 / 进行 / 完成 / 失败 / 中断 |
| `report_versions` | 报告,每仓库一份(markdown、html、章节、元信息、已读、收藏) |
| `report_sections` · `report_fts` · `repo_fts` | 章节与检索索引 |
| `reading_progress` | 阅读进度(高水位) |
| `settings` | 运行配置(由 .env 写入) |

存量库(旧结构)里多出来的表与列不动:不做迁移、不删数据,写入时由 `insert_task` / `insert_report` 给旧列补默认值。

删除只有一条路径 `db.purge_repo`:报告页的「删除报告」调用它,单事务删掉仓库、任务、报告、章节、进度与检索行。

## agent

取材只到文档与工程清单为止:GitHub API 取仓库快照(元信息、README、目录摘要、可读文档清单),不克隆、不读源码。

工具:`repo_overview` / `list_tree` / `read_doc` / `fetch_github` / `web_search` / `deep_research` / `web_fetch`。所有外部请求都经 `app.net.request`:传输层错误(连接被重置、超时)退避重试。

报告结构在 `agents/prompts.py` 与 `agents/runner.py`(结构校验)两处是同一契约,改动要两处同改。渲染管线(`render/pipeline.py`)负责围栏与 Mermaid 整形:模型把带引号的文字直接当节点时,归一成 `标识符["文字"]`;旧报告里的依据块整行丢弃。

## API

| 方法 | 路径 | 说明 |
| ---- | ---- | ---- |
| POST | `/api/refresh` | 刷新列表(后台执行,进行中合并) |
| GET | `/api/refresh` | 刷新进度与上一轮结果 |
| GET | `/api/status` | 流水线概况(报告数、排队数、生成中) |
| GET | `/api/entries` | 报告条目(已读、收藏) |
| GET / PATCH | `/api/reports/{id}/state` | 已读、收藏 |
| GET / PUT | `/api/reports/{id}/progress` | 阅读进度 |
| GET | `/api/reports/{id}/export` | 导出 Markdown |
| DELETE | `/api/reports/{id}` | 删除报告与列表项 |
| GET | `/api/search?q=` | 检索 |
| POST | `/api/site/rebuild` | 手动重建报告站 |
| GET | `/rss.xml` · `/healthz` · `/` | RSS、探活、根路径跳 `/reports/` |

## 配置(.env)

`GITHUB_TOKEN`、`GITHUB_STAR_LIST`(可选,逗号分隔的 Star List URL 或 slug;留空同步全部 star)、`AI_MODEL`、`AI_API_KEY`、`AI_BASE_URL`(可选)、`TAVILY_API_KEY` / `EXA_API_KEY`(可选,未填时检索降级到 DuckDuckGo)。`STARDISSECT_DATA` 可改数据目录。

## 测试

```bash
uv run --project server pytest
```
