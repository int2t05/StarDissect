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

# 品牌标:五角星被一道横切口分成上下两片,下片略向右错开——「星剖」。两片用裁剪矩形切开,描边只负责圆角
STAR_PATH = "M256 56 L304.2 189.7 L446.2 194.2 L334 281.3 L373.6 417.8 L256 338 L138.4 417.8 L178 281.3 L65.8 194.2 L207.8 189.7 Z"
BRAND_MARK = (
    '<svg class="brand-mark" viewBox="0 0 512 512" aria-hidden="true" focusable="false">'
    f'<defs><path id="sd-star" d="{STAR_PATH}"/>'
    '<clipPath id="sd-top"><rect width="512" height="232"/></clipPath>'
    '<clipPath id="sd-bottom"><rect y="272" width="512" height="240"/></clipPath></defs>'
    '<g fill="currentColor" stroke="currentColor" stroke-width="28" stroke-linejoin="round">'
    '<use href="#sd-star" clip-path="url(#sd-top)"/>'
    '<use href="#sd-star" clip-path="url(#sd-bottom)" transform="translate(26 0)"/></g></svg>'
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

# 六大原理模块(对应知识库 01-06):支持新版「【模块】标题」、旧版「0N 板块名」及无前缀标题关键词兜底
SECTIONS = (
    ("01", "语言", "编程语言与代码品味"),
    ("02", "架构", "系统架构与计算机底层"),
    ("03", "AI", "AI 与大模型工程"),
    ("04", "产品", "产品思维与 UI/UX 设计"),
    ("05", "工具", "开发工具与工程环境"),
    ("06", "科研", "科研思维与方法论"),
)
_COVER_NUM_RE = re.compile(r"^0([1-6])(?:\s|$)")
_COVER_TAG_RE = re.compile(r"^[【\[]\s*(语言|架构|AI|产品|工具|科研)\s*[】\]]", re.IGNORECASE)
_TAG_TO_NUM = {short.upper(): num for num, short, _ in SECTIONS}
_KEYWORD_HINTS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("03", ("ai", "llm", "rag", "agent", "mcp", "prompt", "embedding", "模型", "大模型", "智能体", "推理", "微调", "上下文")),
    ("02", ("架构", "底层", "存储", "分布式", "协议", "内核", "并发", "缓存", "数据流", "状态", "网络", "图编排", "沙箱", "隔离", "引擎")),
    ("01", ("语言", "类型", "编译", "内存", "代码", "抽象", "泛型", "所有权", "语法", "品味")),
    ("04", ("产品", "ui", "ux", "交互", "界面", "排版", "设计", "体验", "渲染", "编辑器", "阅读")),
    ("05", ("工具", "cli", "终端", "构建", "打包", "部署", "运维", "环境", "依赖", "插件", "扩展", "脚本", "docker")),
    ("06", ("科研", "论文", "实验", "基准", "评测", "消融", "统计", "假设", "方法论")),
)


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
    """报告覆盖了哪些原理模块:返回 {"01", …, "06"} 里的编号。"""
    found: set[str] = set()
    for s in sections:
        if s.get("level", 2) != 2:
            continue
        title = s["title"].strip()
        if title == "项目定位":
            continue
        if m := _COVER_NUM_RE.match(title):
            found.add(f"0{m.group(1)}")
        elif m := _COVER_TAG_RE.match(title):
            found.add(_TAG_TO_NUM[m.group(1).upper()])
        else:
            low = title.lower()
            for num, words in _KEYWORD_HINTS:
                if any(w in low for w in words):
                    found.add(num)
                    break
    return found


def _cover_chips(covered: set[str], *, large: bool = False) -> str:
    """原理模块标签:首页只展示命中的模块(干净直观),报告页展示命中的模块全称提示。"""
    cls = "cover cover-lg" if large else "cover"
    chips = "".join(
        f'<span class="cover-chip is-on" data-mod="{num}" title="{num} {name}(本报告涉及)">{short}</span>'
        for num, short, name in SECTIONS
        if num in covered
    )
    if not chips:
        return ""
    return f'<span class="{cls}" aria-label="涉及原理模块">{chips}</span>'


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
  <aside class="rail rail-left" aria-label="工具与信息">
    <a class="back" href="/reports/">← 全部报告</a>
    <div class="tool-section" role="group" aria-label="报告操作">
      <p class="tool-title">报告操作</p>
      <div class="tool-actions">
        <button class="btn btn-sm" type="button" data-read-toggle aria-pressed="{'true' if row['read'] else 'false'}">已读</button>
        <button class="btn btn-sm" type="button" data-fav-toggle aria-pressed="{'true' if row['favorited'] else 'false'}">收藏</button>
        <a class="btn btn-sm" href="/api/reports/{row["id"]}/export">导出</a>
        <button class="btn btn-sm btn-danger" type="button" data-delete-report>删除</button>
      </div>
    </div>
    <div class="tool-section" role="group" aria-label="阅读排版">
      <p class="tool-title">阅读排版</p>
      <div class="tool-row">
        <span class="tool-label">字号</span>
        <div class="tool-font">
          <button class="btn btn-sm" type="button" data-font-dec aria-label="减小字号">A−</button>
          <span class="ctrl-value num" data-font-value>17</span>
          <button class="btn btn-sm" type="button" data-font-inc aria-label="增大字号">A+</button>
        </div>
      </div>
      <label class="tool-row">
        <span class="tool-label">行宽</span>
        <select class="select" data-width-select aria-label="行宽">
          <option value="narrow">偏窄</option><option value="normal">标准</option><option value="wide">偏宽</option>
        </select>
      </label>
      <label class="tool-row">
        <span class="tool-label">行高</span>
        <select class="select" data-lh-select aria-label="行高">
          <option value="1.6">紧凑</option><option value="1.8">舒适</option><option value="2.0">宽松</option>
        </select>
      </label>
    </div>
    <dl class="meta">
      <div><dt>语言</dt><dd>{_esc(language)}</dd></div>
      <div><dt>基线</dt><dd class="mono">{_esc(str(row["commit_anchor"] or "")[:7] or "-")}</dd></div>
      <div><dt>生成</dt><dd class="num">{_esc(str(row["created_at"] or "")[:10] or "-")}</dd></div>
    </dl>
  </aside>

  <main class="article">
    <article class="sheet">
      <header class="article-head">
        <p class="kicker">{_esc(language)} · {_esc(str(row["created_at"] or "")[:10] or "-")}</p>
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
                f'<li class="row-item" data-row data-id="{e["row"]["id"]}" data-name="{_esc(e["row"]["full_name"])}" data-read="{1 if e["row"]["read"] else 0}" data-fav="{1 if e["row"]["favorited"] else 0}">'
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
