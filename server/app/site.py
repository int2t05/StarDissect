# 报告阅读站(server/app/site.py):report_versions → reports-site/dist 纯 Python 整树构建
# 前端只有这一处:首页(检索 + 月度列表)与报告页(元信息与阅读设置 / 正文 / 大纲三栏)
import html
import json
import logging
import os
import re
import shutil
import threading
from pathlib import Path

from app import config
from app.db import connect
from app.render import pipeline

logger = logging.getLogger("stardissect.site")

SITE_DIR = config.repo_root() / "reports-site"
ASSETS_DIR = Path(__file__).resolve().parent / "site_assets"

_lock = threading.Lock()
_dirty = threading.Event()

# 主题在首帧前定好,避免闪烁;浅色默认,深色是显式选择
THEME_INIT_SCRIPT = (
    "<script>(function(){try{var t=localStorage.getItem('sd-theme')==='dark'?'dark':'light';"
    "document.documentElement.dataset.theme=t;}catch(e){document.documentElement.dataset.theme='light';}})();</script>"
)

BRAND_MARK = (
    '<svg class="brand-mark" viewBox="0 0 512 512" aria-hidden="true" focusable="false">'
    '<defs><path id="sd-star" d="M256 86 L291.3 187.5 L398.7 189.6 L313.1 254.5 L344.2 357.4 L256 296 '
    'L167.8 357.4 L198.9 254.5 L113.3 189.6 L220.7 187.5 Z"/>'
    '<clipPath id="sd-ct"><rect x="80" y="60" width="352" height="128"/></clipPath>'
    '<clipPath id="sd-cm"><rect x="80" y="196" width="352" height="86"/></clipPath>'
    '<clipPath id="sd-cb"><rect x="80" y="290" width="352" height="110"/></clipPath></defs>'
    '<g fill="currentColor">'
    '<g clip-path="url(#sd-cb)"><use href="#sd-star" transform="translate(30 14)" opacity="0.4"/></g>'
    '<g clip-path="url(#sd-cm)"><use href="#sd-star" transform="translate(15 7)" opacity="0.7"/></g>'
    '<g clip-path="url(#sd-ct)"><use href="#sd-star"/></g></g></svg>'
)
ICON_SUN = (
    '<svg class="icon-sun" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" '
    'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
    '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l-1.41 1.41'
    'M2 12h2M20 12h2M6.34 17.66l-1.41 1.41M19.07 4.93l-1.41-1.41"/></svg>'
)
ICON_MOON = (
    '<svg class="icon-moon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" '
    'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
    '<path d="M20 14.5A8.5 8.5 0 0 1 9.5 4a8.5 8.5 0 1 0 10.5 10.5Z"/></svg>'
)

# 五板块的编号与名称:报告主章节标题以「0N」开头即视为覆盖该板块
SECTIONS = (
    ("01", "编程语言与代码品味"),
    ("02", "系统架构与计算机底层"),
    ("03", "AI 与大模型工程"),
    ("04", "产品思维与 UI/UX 设计"),
    ("05", "开发工具与工程环境"),
)
_COVER_RE = re.compile(r"^0([1-5])(?:\s|$)")


def repo_slug(full_name: str) -> str:
    """仓库 → URL 片段:`/` 换 `__`。"""
    return full_name.replace("/", "__")


def _esc(value: object) -> str:
    return html.escape(str(value), quote=True)


def _header() -> str:
    return (
        '<header class="site-header"><div class="site-header-inner">'
        f'<a class="brand" href="/reports/">{BRAND_MARK}<span>星剖</span><span class="brand-sub">StarDissect</span></a>'
        f'<button class="theme-toggle" type="button" data-theme-toggle aria-label="切换深浅色" title="切换深浅色">'
        f"{ICON_SUN}{ICON_MOON}</button>"
        "</div></header>"
    )


def _page_shell(title: str, body_html: str) -> str:
    return f"""<!DOCTYPE html>
<html lang="zh-CN" data-theme="light">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>{_esc(title)}</title>
  {THEME_INIT_SCRIPT}
  <link rel="icon" href="/reports/assets/favicon.svg" type="image/svg+xml">
  <link rel="stylesheet" href="/reports/assets/tokens.css">
  <link rel="stylesheet" href="/reports/assets/shell.css">
  <link rel="stylesheet" href="/reports/assets/site.css">
</head>
<body>
  {_header()}
  {body_html}
  <script src="/reports/assets/app.js" defer></script>
</body>
</html>
"""


def _coverage(sections: list[dict]) -> set[str]:
    """报告覆盖了哪些板块:返回 {"01", …, "05"} 里的编号。"""
    return {f"0{m.group(1)}" for s in sections if (m := _COVER_RE.match(s["title"].strip()))}


def _cover_chips(covered: set[str], *, large: bool = False) -> str:
    """五板块覆盖条:命中的板块点亮,未涉及的留空——一眼看出这份报告讲了什么。"""
    cls = "cover cover-lg" if large else "cover"
    chips = "".join(
        f'<span class="cover-chip{" is-on" if num in covered else ""}" title="{num} {name}'
        f'{"(本报告涉及)" if num in covered else "(本报告未涉及)"}">{num}</span>'
        for num, name in SECTIONS
    )
    return f'<span class="{cls}" aria-label="五板块覆盖">{chips}</span>'


def _toc_items(sections: list[dict]) -> str:
    return "".join(
        f'<li><a class="toc-link{" toc-link--h3" if s["level"] == 3 else ""}" href="#sec-{s["seq"]}" '
        f'data-seq="{s["seq"]}">{_esc(s["title"])}</a></li>'
        for s in sections
    )


def _report_page(entry: dict, newer: dict | None, older: dict | None) -> str:
    row = entry["row"]
    full_name = row["full_name"]
    meta = json.loads(row["meta_json"] or "{}")
    language = row["language"] or "未知语言"
    toc = _toc_items(entry["sections"])

    def pager(target: dict | None, label: str, before: str, after: str) -> str:
        if not target:
            return f'<span class="pager-link is-empty"><span class="pager-label">{label}</span></span>'
        t = target["row"]
        return (f'<a class="pager-link" href="/reports/{_esc(repo_slug(t["full_name"]))}/{t["id"]}/">'
                f'<span class="pager-label">{label}</span>'
                f'<span class="pager-name">{before}{_esc(t["full_name"])}{after}</span></a>')

    body = f"""<div class="reader">
  <aside class="rail rail-left" aria-label="报告信息与阅读设置">
    <a class="back" href="/reports/">← 全部报告</a>
    <dl class="meta">
      <div><dt>语言</dt><dd>{_esc(language)}</dd></div>
      <div><dt>基线</dt><dd class="mono">{_esc(str(row["commit_anchor"] or "")[:7] or "-")}</dd></div>
      <div><dt>生成</dt><dd class="num">{_esc(str(row["created_at"] or "")[:10] or "-")}</dd></div>
    </dl>
    <div class="ctrl" role="group" aria-label="阅读排版">
      <div class="ctrl-row">
        <span class="ctrl-label">字号</span>
        <button class="btn btn-sm" type="button" data-font-dec aria-label="减小字号">A−</button>
        <span class="ctrl-value num" data-font-value>17</span>
        <button class="btn btn-sm" type="button" data-font-inc aria-label="增大字号">A+</button>
      </div>
      <label class="ctrl-row"><span class="ctrl-label">行宽</span>
        <select class="select" data-width-select aria-label="行宽">
          <option value="narrow">偏窄</option><option value="normal">标准</option><option value="wide">偏宽</option>
        </select>
      </label>
      <label class="ctrl-row"><span class="ctrl-label">行高</span>
        <select class="select" data-lh-select aria-label="行高">
          <option value="1.6">紧凑</option><option value="1.8">舒适</option><option value="2.0">宽松</option>
        </select>
      </label>
    </div>
    <div class="rail-actions">
      <button class="btn" type="button" data-read-toggle aria-pressed="{1 if row["read"] else 0}">已读</button>
      <button class="btn" type="button" data-fav-toggle aria-pressed="{1 if row["favorited"] else 0}">收藏</button>
      <a class="btn" href="/api/reports/{row["id"]}/export">导出 Markdown</a>
      <button class="btn btn-danger" type="button" data-delete-report>删除报告</button>
    </div>
  </aside>

  <main class="article">
    <article class="sheet">
      <header class="article-head">
        <p class="kicker">{_esc(language)}</p>
        <h1 class="article-title"><a href="https://github.com/{_esc(full_name)}" target="_blank" rel="noopener noreferrer">{_esc(full_name)}</a></h1>
        <p class="article-tagline">{_esc(meta.get("tagline") or row["description"] or "")}</p>
        {_cover_chips(entry["covered"], large=True)}
      </header>
      <details class="toc-inline">
        <summary>本页大纲</summary>
        <ul class="toc-list">{toc}</ul>
      </details>
      <div class="prose">{entry["html"]}</div>
    </article>
    <nav class="pager" aria-label="相邻报告">
      {pager(older, "上一篇", "← ", "")}
      {pager(newer, "下一篇", "", " →")}
    </nav>
  </main>

  <aside class="rail rail-right" aria-label="本页大纲">
    <nav class="toc">
      <p class="toc-title">本页大纲</p>
      <ul class="toc-list">{toc}</ul>
    </nav>
  </aside>
</div>
<a class="resume is-hidden" data-resume href="#">继续上次阅读</a>"""
    return _page_shell(f"{full_name} · 星剖报告", body)


def _home_page(entries: list[dict]) -> str:
    total = len(entries)
    if not entries:
        listing = '<p class="empty">还没有报告。点「刷新列表」同步 star 与 Trending,缺报告的仓库会自动排队分析。</p>'
    else:
        groups: dict[str, list[dict]] = {}
        for e in entries:
            groups.setdefault(str(e["row"]["created_at"])[:7] or "无日期", []).append(e)
        blocks = []
        for month, items in groups.items():
            rows = "".join(
                f'<li class="row-item" data-row data-id="{e["row"]["id"]}" data-read="{1 if e["row"]["read"] else 0}">'
                f'<a class="row" href="/reports/{_esc(repo_slug(e["row"]["full_name"]))}/{e["row"]["id"]}/">'
                f'<span class="row-main"><span class="row-name"><span class="dot" data-dot></span>'
                f'{_esc(e["row"]["full_name"])}</span>'
                f'<span class="row-tagline">{_esc(e["tagline"])}</span></span>'
                f'<span class="row-meta">{_cover_chips(e["covered"])}'
                f'<span class="row-date num">{_esc(str(e["row"]["created_at"])[:10])}</span></span></a></li>'
                for e in items
            )
            blocks.append(
                f'<section class="month" data-month><h3 class="month-title mono">{_esc(month)}</h3>'
                f'<ul class="rows">{rows}</ul></section>'
            )
        listing = "".join(blocks) + '<p class="empty is-hidden" data-empty>没有符合条件的报告。</p>'

    body = f"""<main class="home">
  <header class="home-head">
    <p class="kicker">开源原理导读</p>
    <h1 class="home-title">报告</h1>
    <p class="home-sub">每个 star 仓库一份导读:讲清它背后的原理,不讲源码。</p>
    <div class="home-tools">
      <p class="home-stats num"><b>{total}</b> 篇报告<span data-unread-stat></span><span data-pipeline-stat></span></p>
      <button class="btn btn-sm" type="button" data-refresh>刷新列表</button>
    </div>
    <p class="refresh-note is-hidden" data-refresh-note></p>
    <div class="search{"" if entries else " is-hidden"}" data-search>
      <input class="input search-input" type="search" data-search-input placeholder="搜索报告、仓库…" aria-label="全文检索" autocomplete="off">
      <kbd class="search-kbd">/</kbd>
      <div class="search-panel is-hidden" data-search-panel></div>
    </div>
  </header>

  <section class="listing">
    <header class="listing-head{"" if entries else " is-hidden"}">
      <h2 class="listing-title">全部报告</h2>
      <div class="chips" role="group" aria-label="筛选">
        <button class="chip is-active" type="button" data-state="all">全部</button>
        <button class="chip" type="button" data-state="unread">未读</button>
        <button class="chip" type="button" data-state="favorited">收藏</button>
      </div>
      <span class="listing-count num" data-listing-count>{total} 篇</span>
    </header>
    <div data-listing>{listing}</div>
  </section>
</main>
<div class="help is-hidden" data-help>
  <div class="help-panel">
    <h2>键盘快捷键</h2>
    <p><kbd>/</kbd> 搜索 · <kbd>j</kbd>/<kbd>k</kbd> 移动 · <kbd>o</kbd>/<kbd>Enter</kbd> 打开</p>
    <p><kbd>m</kbd> 已读 · <kbd>f</kbd> 收藏 · <kbd>g</kbd><kbd>g</kbd> 回顶 · <kbd>G</kbd> 到底 · <kbd>?</kbd> 本帮助</p>
  </div>
</div>"""
    return _page_shell("报告 · 星剖", body)


def build_site(conn, out_dir: Path | None = None) -> Path:
    """把全部报告渲染成静态 HTML 到 reports-site/dist/。"""
    rows = conn.execute(
        """SELECT v.id, v.commit_anchor, v.created_at, v.markdown, v.meta_json, v.read, v.favorited,
                  r.full_name, r.description, r.language
           FROM report_versions v JOIN repos r ON r.id=v.repo_id ORDER BY v.id DESC"""
    ).fetchall()
    entries: list[dict] = []
    for row in rows:
        article_html, sections, _ = pipeline.render(row["markdown"])
        meta = json.loads(row["meta_json"] or "{}")
        entries.append({
            "row": row, "html": article_html, "sections": sections, "covered": _coverage(sections),
            "tagline": meta.get("tagline") or row["description"] or "",
        })

    dist = Path(out_dir) if out_dir else config.reports_site_dist()
    stage = dist.with_name(dist.name + ".building")
    if stage.exists():
        shutil.rmtree(stage)
    (stage / "assets" / "vendor").mkdir(parents=True, exist_ok=True)

    for name in ("tokens.css", "shell.css", "site.css", "app.js", "favicon.svg"):
        shutil.copy2(ASSETS_DIR / name, stage / "assets" / name)
    shutil.copy2(ASSETS_DIR / "vendor" / "mermaid.min.js", stage / "assets" / "vendor" / "mermaid.min.js")

    for i, entry in enumerate(entries):
        row = entry["row"]
        target = stage / repo_slug(row["full_name"]) / str(row["id"]) / "index.html"
        target.parent.mkdir(parents=True, exist_ok=True)
        # rows 按 id 降序:前一条更新,后一条更早
        target.write_text(_report_page(entry, entries[i - 1] if i else None, entries[i + 1] if i + 1 < len(entries) else None),
                          encoding="utf-8", newline="\n")
    (stage / "index.html").write_text(_home_page(entries), encoding="utf-8", newline="\n")

    if dist.exists():
        shutil.rmtree(dist)
    stage.replace(dist)
    logger.info("报告站构建完成:%d 份报告 -> %s", len(entries), dist)
    return dist


def schedule_rebuild() -> None:
    """异步重建:单工人收口,STARDISSECT_SITE_REBUILD=0 时跳过。"""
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
    """同步重建(CLI/部署脚本用)。"""
    if not _guards_ok():
        raise RuntimeError("报告站重建已被 STARDISSECT_SITE_REBUILD=0 关闭")
    build_site(connect(config.db_path()))
