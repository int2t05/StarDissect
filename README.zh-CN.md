# 星剖 StarDissect

[English](README.md) | 简体中文

[![Python](https://img.shields.io/badge/Python-3.13+-3776AB?style=flat-square&logo=python&logoColor=white)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/License-MIT-green?style=flat-square)](LICENSE)

自托管的 GitHub Star 导读工具:为每个仓库生成一份**讲原理**的中文报告,前端只负责把报告读出来。读者是刚入门的开发者,学开源项目背后的原理,不读源码。

- **仓库列表**:我的 star ∪ GitHub Trending(去重),每 8 小时或手动刷新;只增不删。
- **原理导读**:「项目定位」+ 五板块中项目真实涉及的部分(编程语言与代码品味 / 系统架构与计算机底层 / AI 与大模型工程 / 产品思维与 UI/UX 设计 / 开发工具与工程环境);只读文档与工程清单。
- **阅读站**:`/reports/` 静态页——检索、列表、续读、字号 / 行宽 / 行高、深浅色、键盘导航。
- **手动删除**:在报告页删除报告,仓库列表里的对应项一并删除;仓库若仍在 star 或 Trending 里,下次刷新会重新生成。

## 快速开始

依赖:Python 3.13+ 与 [uv](https://docs.astral.sh/uv/)。

```bash
cp .env.example .env   # 填入 GITHUB_TOKEN / AI_*
uv run --project server python -m uvicorn app.main:app --app-dir server --port 8000
```

打开 http://127.0.0.1:8000 会跳到 `/reports/`,点「刷新列表」开始。

## 测试

```bash
uv run --project server pytest
```

## 文档

| 文档 | 内容 |
| ---- | ---- |
| [docs/PRD.md](docs/PRD.md) | 目标、仓库列表、报告结构、规则 |
| [docs/TECH.md](docs/TECH.md) | 架构、目录、数据、agent、API |
| [docs/uiux/UIUX.md](docs/uiux/UIUX.md) | 界面设计定稿 |
| [docs/TODO.md](docs/TODO.md) | 待决事项与已知限制 |
| [AGENTS.md](AGENTS.md) | 给编码 agent 的项目约定 |

## 部署

`bash scripts/deploy.sh`:推送 → 服务器拉取 → 备份数据库 → 重建报告站 → 重启。

## License

[MIT](LICENSE)
