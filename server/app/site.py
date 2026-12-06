# 报告阅读站(server/app/site.py):report_versions → reports-site/dist 纯 Python 整树构建
# 彻底移除 VitePress 与 Node 构建链，直接复用 app.render.pipeline 输出证据块、Mermaid 与章节锚点。
import html
import logging
import os
import shutil
import threading
from pathlib import Path

from app import config
from app.db import connect
from app.render import pipeline

logger = logging.getLogger("stardissect.site")

SITE_DIR = config.repo_root() / "reports-site"
ASSETS_DIR = Path(__file__).resolve().parent / "site_assets"
SHARED_TOKENS = config.repo_root() / "shared" / "design-tokens.css"

_lock = threading.Lock()
_dirty = threading.Event()

THEME_INIT_SCRIPT = (
    "<script>(function(){try{var t=localStorage.getItem('sd-theme');"
    "if(!t){t=window.matchMedia&&window.matchMedia('(prefers-color-scheme: dark)').matches?'dark':'light';}"
    "document.documentElement.dataset.theme=t;}catch(e){document.documentElement.dataset.theme='light';}})();</script>"
)

ICON_THEME = (
    '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" '
    'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
    '<circle cx="12" cy="12" r="4"/>'
    '<path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41'
    'M2 12h2M20 12h2M6.34 17.66l-1.41 1.41M19.07 4.93l-1.41 1.41"/>'
    "</svg>"
)


def repo_slug(full_name: str) -> str:
    """仓库 → URL 片段:与导出文件名同一规则，`/` 换 `__`。"""
    return full_name.replace("/", "__")


def _esc(value: object) -> str:
    return html.escape(str(value), quote=True)


def _page_shell(title: str, body_html: str, *, active_nav: str) -> str:
    reports_cls = "nav-link is-active" if active_nav == "reports" else "nav-link"
    return f"""<!DOCTYPE html>
<html lang="zh-CN" data-theme="light">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>{_esc(title)}</title>
  {THEME_INIT_SCRIPT}
  <link rel="stylesheet" href="/reports/assets/tokens.css">
  <link rel="stylesheet" href="/reports/assets/site.css">
</head>
<body>
  <div class="brand-bar" aria-hidden="true"></div>
  <header class="site-header">
    <div class="header-inner">
      <a class="brand-link" href="/reports/">StarDissect 报告</a>
      <nav class="site-nav" aria-label="主导航">
        <a class="nav-link" href="/">管理台</a>
        <a class="{reports_cls}" href="/reports/">报告站</a>
        <button class="theme-toggle" type="button" data-theme-toggle aria-label="切换主题" title="切换主题">
          {ICON_THEME}
        </button>
      </nav>
    </div>
  </header>
  {body_html}
  <script src="/reports/assets/app.js" defer></script>
</body>
</html>
"""


def _render_report_page(row) -> str:
    article_html, sections, _ = pipeline.render(row["markdown"])
    full_name = row["full_name"]
    version_no = row["version_no"]
    commit_short = str(row["commit_anchor"] or "")[:7]
    created_at = str(row["created_at"] or "")[:16]
    gh_url = f"https://github.com/{full_name}"

    toc_html = ""
    if sections:
        links = "".join(
            f'<li><a class="toc-link{" toc-link--h3" if s["level"] == 3 else ""}" href="#sec-{s["seq"]}">'
            f'{_esc(s["title"])}</a></li>'
            for s in sections
        )
        toc_html = f'<section class="side-card"><div class="side-title">章节目录</div><ul class="toc-list">{links}</ul></section>'

    toc_rail = (
        f'<aside class="reader-toc-rail" aria-label="章节目录">{toc_html}</aside>'
        if toc_html
        else '<aside class="reader-toc-rail" aria-label="章节目录"></aside>'
    )

    sidebar = (
        '<aside class="reader-sidebar" aria-label="报告信息">'
        '<section class="side-card">'
        '<div class="side-title">报告元信息</div>'
        '<div class="meta-list">'
        f'<div>仓库：<a href="{_esc(gh_url)}" target="_blank" rel="noopener noreferrer"><b>{_esc(full_name)}</b></a></div>'
        f"<div>版本：<b>v{_esc(version_no)}</b></div>"
        f"<div>基线：<b>{_esc(commit_short or '-')}</b></div>"
        f"<div>生成：<b>{_esc(created_at or '-')}</b></div>"
        "</div></section>"
        '<section class="side-card">'
        '<div class="side-title">阅读排版</div>'
        '<div class="ctrl-group">'
        '<div class="ctrl-row">'
        '<button class="ctrl-btn" type="button" data-font-dec>字号 A-</button>'
        '<button class="ctrl-btn" type="button" data-font-inc>字号 A+</button>'
        "</div>"
        '<select class="ctrl-select" data-width-select aria-label="行宽">'
        '<option value="narrow">行宽：偏窄 (60ch)</option>'
        '<option value="normal">行宽：标准 (72ch)</option>'
        '<option value="wide">行宽：偏宽 (86ch)</option>'
        "</select>"
        '<select class="ctrl-select" data-lh-select aria-label="行高">'
        '<option value="1.6">行高：紧凑 (1.6)</option>'
        '<option value="1.75">行高：舒适 (1.75)</option>'
        '<option value="2.0">行高：宽松 (2.0)</option>'
        "</select></div></section>"
        "</aside>"
    )

    body = (
        '<div class="reader-shell">'
        f"{sidebar}"
        f'<main class="article-card"><article class="prose">{article_html}</article></main>'
        f"{toc_rail}"
        "</div>"
    )
    return _page_shell(f"{full_name} v{version_no} · StarDissect", body, active_nav="reports")


def _render_home_page(rows) -> str:
    if not rows:
        content = '<div class="empty-state">还没有报告：跑一轮分析后，这里会按月列出全部报告。</div>'
        toolbar = ""
    else:
        toolbar = (
            '<div class="toolbar">'
            '<input class="search-input" type="search" data-report-search '
            'placeholder="搜索仓库名或版本号..." aria-label="筛选报告">'
            f'<span class="page-sub">共 {len(rows)} 份报告</span>'
            "</div>"
        )
        groups: dict[str, list] = {}
        for row in rows:
            month = str(row["created_at"])[:7] or "无日期"
            groups.setdefault(month, []).append(row)
        blocks = []
        for month, items in groups.items():
            li_parts = []
            for row in items:
                full_name = row["full_name"]
                slug = repo_slug(full_name)
                ver = row["version_no"]
                vid = row["id"]
                day = str(row["created_at"])[:10]
                search_key = _esc(f"{full_name} v{ver} {day}")
                li_parts.append(
                    f'<li class="report-row" data-report-row data-search="{search_key}">'
                    f'<a class="report-link" href="/reports/{_esc(slug)}/{_esc(vid)}/">'
                    f'<span class="report-name">{_esc(full_name)}</span>'
                    f'<span class="report-meta"><span class="ver-pill">v{_esc(ver)}</span><span>{_esc(day)}</span></span>'
                    "</a></li>"
                )
            blocks.append(
                f'<section class="month-group" data-month-group>'
                f'<h2 class="month-heading">{_esc(month)}</h2>'
                f'<ul class="report-list">{"".join(li_parts)}</ul>'
                "</section>"
            )
        content = "".join(blocks)

    body = (
        '<main class="home-shell">'
        '<header class="page-head">'
        '<div class="page-kicker">源码深读</div>'
        '<h1 class="page-title">StarDissect 报告</h1>'
        '<p class="page-sub">GitHub Star 仓库的深度分析报告，按月归档，新的在前。</p>'
        "</header>"
        f"{toolbar}{content}"
        "</main>"
    )
    return _page_shell("StarDissect 报告", body, active_nav="reports")


def build_site(conn, out_dir: Path | None = None) -> Path:
    """将未归档报告直接渲染为纯静态 HTML 到 reports-site/dist/。"""
    rows = conn.execute(
        """SELECT v.id, v.version_no, v.commit_anchor, v.created_at, v.markdown, r.full_name
           FROM report_versions v JOIN repos r ON r.id=v.repo_id
           WHERE v.archived=0 AND r.archived=0 ORDER BY v.id DESC"""
    ).fetchall()

    dist = Path(out_dir) if out_dir else config.reports_site_dist()
    stage = dist.with_name(dist.name + ".building")
    if stage.exists():
        shutil.rmtree(stage)
    (stage / "assets").mkdir(parents=True, exist_ok=True)

    shutil.copy2(SHARED_TOKENS, stage / "assets" / "tokens.css")
    shutil.copy2(ASSETS_DIR / "site.css", stage / "assets" / "site.css")
    shutil.copy2(ASSETS_DIR / "app.js", stage / "assets" / "app.js")

    for row in rows:
        slug = repo_slug(row["full_name"])
        target = stage / slug / str(row["id"]) / "index.html"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(_render_report_page(row), encoding="utf-8", newline="\n")

    (stage / "index.html").write_text(_render_home_page(rows), encoding="utf-8", newline="\n")

    if dist.exists():
        shutil.rmtree(dist)
    stage.replace(dist)
    logger.info("报告站纯静态构建完成:%d 份报告 -> %s", len(rows), dist)
    return dist


# 兼容旧调用名
export_site = build_site


def schedule_rebuild_for(full_name: str, version_id: int) -> None:
    """报告删除后的定向触发:对应页面目录存在才排程。"""
    if (config.reports_site_dist() / repo_slug(full_name) / str(version_id)).exists():
        schedule_rebuild()


def schedule_rebuild() -> None:
    """异步重建:单工人收口，STARDISSECT_SITE_REBUILD=0 时跳过。"""
    if not _guards_ok():
        return
    _dirty.set()
    if _lock.acquire(blocking=False):
        threading.Thread(target=_worker, daemon=True).start()


def _guards_ok() -> bool:
    return os.environ.get("STARDISSECT_SITE_REBUILD") != "0"


def _worker() -> None:
    try:
        while _dirty.is_set():
            _dirty.clear()
            try:
                build_site(connect(config.db_path()))
            except Exception:
                logger.exception("报告站重建失败(不致命,下次触发再试)")
    finally:
        _lock.release()


def rebuild_now() -> None:
    """同步重建(CLI/部署脚本用):直接由 Python 构建静态报告站。"""
    if not _guards_ok():
        raise RuntimeError("报告站重建已被 STARDISSECT_SITE_REBUILD=0 关闭")
    build_site(connect(config.db_path()))
