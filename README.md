# StarDissect

English | [简体中文](README.zh-CN.md)

[![Python](https://img.shields.io/badge/Python-3.13+-3776AB?style=flat-square&logo=python&logoColor=white)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/License-MIT-green?style=flat-square)](LICENSE)

Self-hosted GitHub Star reading workbench: writes a **principle-first** Chinese guide for each repository, and the frontend only displays it. The reader is a developer new to the field who wants to learn the ideas behind an open-source project, not to read its source code.

- **Repo list**: your stars ∪ GitHub Trending (deduplicated), refreshed every 8 hours or on demand; append-only.
- **Principle-first reports**: "Positioning" + whichever of five sections the project really involves (Languages & Code Taste / Systems & Architecture / AI & LLM Engineering / Product Thinking & UI/UX / Dev Tooling & Environment); the agent reads only docs and manifests.
- **Reading site**: `/reports/` static pages — search, list, resume reading, font size / width / line height, light & dark themes, keyboard navigation.
- **Manual deletion**: delete a report on its page and the repo leaves the list; if the repo is still in your stars or Trending, the next refresh regenerates it.

## Quick Start

Requires Python 3.13+ with [uv](https://docs.astral.sh/uv/).

```bash
cp .env.example .env   # Fill in GITHUB_TOKEN / AI_*
uv run --project server python -m uvicorn app.main:app --app-dir server --port 8000
```

Open http://127.0.0.1:8000 — it redirects to `/reports/`; click "刷新列表" to start.

## Testing

```bash
uv run --project server pytest
```

## Documentation

| Doc | Content |
| --- | --- |
| [docs/PRD.md](docs/PRD.md) | Goals, repo list, report structure, rules |
| [docs/TECH.md](docs/TECH.md) | Architecture, layout, data, agent, API |
| [docs/uiux/UIUX.md](docs/uiux/UIUX.md) | UI design decisions |
| [docs/TODO.md](docs/TODO.md) | Open items and known limits |
| [AGENTS.md](AGENTS.md) | Project conventions for coding agents |

## Deployment

`bash scripts/deploy.sh`: push → pull on the server → back up the database → rebuild the reading site → restart.

## License

[MIT](LICENSE)
