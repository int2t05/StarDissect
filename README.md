# StarDissect

English | [简体中文](README.zh-CN.md)

[![Python](https://img.shields.io/badge/Python-3.13+-3776AB?style=flat-square&logo=python&logoColor=white)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/License-MIT-green?style=flat-square)](LICENSE)

Self-hosted GitHub Star deep-analysis workbench: automatically syncs and classifies your starred repositories, dispatches an analysis agent to read the actual source code, and produces source-anchored deep-reading reports with verifiable evidence.

Every claim in a report is attributed to one of five evidence categories (Source Fact / Author Note / Analytical Inference / External Context / Unknown or Conflict), with Source Facts anchored to `path:line` and a snapshot of the analyzed code.

## Features

- **Automatic Sync**: Scheduled/manual GitHub Star sync, filtering forks and archived repos; unstarred repos are marked rather than deleted.
- **Smart Classification**: 7 primary types (`app`, `framework`, `cli`, `tutorial`, `awesome-list`, `paper`, `hybrid`) with rationale and confidence levels; deep-reading can refine types unless manually locked.
- **Custom Domains**: User-defined domain categories (e.g., Frontend / Backend / AI) orthogonal to primary types and tags.
- **Managed Analysis Queue**: Supports pause, priority, cancel, and retry; bounded by agent turn limits and timeouts, with full state recovery after restarts.
- **Evidence-Anchored Reports**: Structured reports with TOC anchors, syntax highlighting, local search, Markdown export, RSS feed (`/rss.xml`), and a pure static reading site (`/reports/`).
- **Knowledge Notes & Full-Text Search**: Independent knowledge items linked to evidence, backed by SQLite FTS5 across reports, knowledge items, and repository metadata.

## Architecture

```mermaid
flowchart LR
  A["GitHub Stars"] -->|Scheduled + Manual| B["Repo Store"]
  B --> C{"Auto Classify"}
  C --> D["Analysis Queue<br/>Turn & Time Bounded"]
  D --> E["pydantic-ai Agent<br/>Deep Source Reading"]
  E --> F["Versioned Reports + Knowledge"]
  F --> G["Web Workbench"] & H["/reports/ Static Site"] & I["Markdown Export"] & J["/rss.xml"]
```

Modular monolith: FastAPI + SQLite (WAL + FTS5) + `pydantic-ai` agent + Vue 3 frontend + pure Python static report builder (`server/app/site.py`). Design decisions are documented in [docs/design/adr/](docs/design/adr/).

## Quick Start

Requires Python 3.13+ with [uv](https://docs.astral.sh/uv/), Node.js 20+, and `git`.

```bash
# 1. Configure secrets (.env is gitignored)
cp .env.example .env   # Fill in GITHUB_TOKEN / AI_* / search keys

# 2. Build Vue 3 workbench UI
cd web && npm install && npm run build && cd ..

# 3. Start server (data stored in data/)
uv run --project server python -m uvicorn app.main:app --app-dir server --port 8000

# 4. Open http://127.0.0.1:8000 -> Settings -> Sync Now
```

## Testing

```bash
uv run --project server pytest
cd web && npm run build
```

## Documentation

| Doc | Content |
| --- | --- |
| [docs/PRD.md](docs/PRD.md) | Product requirements (goals, flows, boundaries) |
| [docs/v1.0/prd.md](docs/v1.0/prd.md) | v1.0 detailed specifications |
| [docs/TECH.md](docs/TECH.md) | Architecture overview and decision index |
| [docs/design/adr/](docs/design/adr/) | Architecture Decision Records |
| [docs/uiux/UIUX.md](docs/uiux/UIUX.md) | UI/UX tokens, typography, and interactions |

## License

[MIT](LICENSE)
