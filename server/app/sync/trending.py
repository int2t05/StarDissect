# Trending 榜单读取:抓取 auto-trend 静态站的 RSS 日期列表与日报页面,解析出项目清单并入列
# 外部内容只读不执行:HTML 用标准库解析,仓库名经白名单校验后才拼 GitHub API 地址
import html
import logging
import re
import sqlite3
import time
from html.parser import HTMLParser

import httpx

from app import config
from app.db import insert_repo

logger = logging.getLogger("stardissect.trending")

_REPO_NAME = re.compile(r"^[A-Za-z0-9_.\-]+/[A-Za-z0-9_.\-]+$")
_ITEM_RE = re.compile(r"<item>(.*?)</item>", re.S)
_LINK_RE = re.compile(r"<link>\s*([^<\s]+)\s*</link>")
_DATE_RE = re.compile(r"(\d{4}-\d{2}-\d{2})\.html")
_META_RE = re.compile(r"\+?\s*([\d,]+)\s*今日新增")
_TOTAL_RE = re.compile(r"([\d,]+)\s*总星数")
_GITHUB_REPO_URL = re.compile(r"^https://github\.com/([A-Za-z0-9_.\-]+/[A-Za-z0-9_.\-]+)/?$")

# 已抓取日报的内存缓存:(站点, 日期) → (写入时间, 解析结果)
_day_cache: dict[tuple[str, str], tuple[float, dict]] = {}


def _valid_repo_name(name: str) -> bool:
    """owner/repo 形态,且不含 `..` 路径段(防路径穿越)。"""
    return bool(_REPO_NAME.match(name)) and ".." not in name.split("/")


def _num(text: str | None) -> int | None:
    if not text:
        return None
    digits = text.replace(",", "").strip()
    return int(digits) if digits.isdigit() else None


def _blank_item(full_name: str) -> dict:
    return {
        "rank": None, "full_name": full_name, "url": f"https://github.com/{full_name}",
        "language": "", "stars_today": None, "total_stars": None, "summary": "",
    }


class _DailyParser(HTMLParser):
    """把 auto-trend 日报页解析成项目清单。两种版式都认:
    旧版只有「项目详情」(h3 + 星数行 + 引用块摘要);新版另有「今日榜单」表格给出名次。"""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.items: list[dict] = []
        self._by_name: dict[str, dict] = {}
        self.trend_parts: list[str] = []
        self._section = ""          # 当前 h2 小节名
        self._skip = 0              # script/style 嵌套深度
        self._in_h2 = False
        self._h2_parts: list[str] = []
        self._in_h3 = False
        self._h3_parts: list[str] = []
        self._h3_href = ""
        self._in_quote = 0
        self._quote_parts: list[str] = []
        self._in_p = False
        self._p_parts: list[str] = []
        self._current: dict | None = None
        self._meta_done = False
        self._cell: list[str] | None = None
        self._row: list[str] = []
        self._row_href = ""
        self._cell_href = ""
        self._in_a = False
        self._a_href = ""

    # ---- 标签开关 ----
    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in ("script", "style"):
            self._skip += 1
            return
        if tag in ("main", "aside", "nav", "footer"):
            # 页面外壳里的段落(页脚、导航、侧栏)不属于任何小节
            self._section = ""
        if tag == "h2":
            self._in_h2, self._h2_parts = True, []
        elif tag == "h3":
            self._in_h3, self._h3_parts, self._h3_href = True, [], ""
        elif tag == "p":
            self._in_p, self._p_parts = True, []
        elif tag == "blockquote":
            self._in_quote += 1
            if self._in_quote == 1:
                self._quote_parts = []
        elif tag == "tr":
            self._row, self._row_href = [], ""
        elif tag in ("td", "th"):
            self._cell, self._cell_href = [], ""
        elif tag == "a":
            self._in_a = True
            self._a_href = dict(attrs).get("href") or ""

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style"):
            self._skip = max(0, self._skip - 1)
            return
        if tag == "h2":
            self._in_h2 = False
            self._section = "".join(self._h2_parts).strip()
        elif tag == "h3":
            self._in_h3 = False
            self._open_project("".join(self._h3_parts).strip(), self._h3_href)
        elif tag == "p":
            self._in_p = False
            self._close_paragraph("".join(self._p_parts).strip())
        elif tag == "blockquote":
            self._in_quote = max(0, self._in_quote - 1)
            if self._in_quote == 0 and self._current and not self._current["summary"]:
                self._current["summary"] = " ".join("".join(self._quote_parts).split())
        elif tag == "a":
            self._in_a = False
            name = _GITHUB_REPO_URL.match(self._a_href)
            if name:
                if self._in_h3:
                    self._h3_href = name.group(1)
                elif self._cell is not None:
                    self._cell_href = name.group(1)
        elif tag in ("td", "th"):
            if self._cell is not None:
                self._row.append(" ".join("".join(self._cell).split()))
                if self._cell_href:
                    self._row_href = self._cell_href
            self._cell = None
        elif tag == "tr":
            self._close_row()

    def handle_data(self, data: str) -> None:
        if self._skip:
            return
        if self._in_h2:
            self._h2_parts.append(data)
        if self._in_h3:
            self._h3_parts.append(data)
        if self._in_quote:
            self._quote_parts.append(data)
        if self._in_p and not self._in_quote:
            self._p_parts.append(data)
        if self._cell is not None:
            self._cell.append(data)

    # ---- 语义收口 ----
    def _open_project(self, text: str, href_name: str) -> None:
        name = href_name or (text if _valid_repo_name(text) else "")
        if not _valid_repo_name(name):
            return
        self._current = self._by_name.get(name)
        if self._current is None:
            self._current = _blank_item(name)
            self._by_name[name] = self._current
            self.items.append(self._current)
        self._meta_done = False

    def _close_paragraph(self, text: str) -> None:
        if not text:
            return
        if self._section == "项目详情" and self._current and not self._meta_done:
            # 星数行形如「Rust ★ +202 今日新增 · 40,248 总星数」;缺失时只取首个词作语言
            self._meta_done = True
            today, total = _META_RE.search(text), _TOTAL_RE.search(text)
            self._current["stars_today"] = _num(today.group(1)) if today else self._current["stars_today"]
            self._current["total_stars"] = _num(total.group(1)) if total else self._current["total_stars"]
            if not self._current["language"]:
                self._current["language"] = text.split("★")[0].strip().split(" ")[0]
        elif self._section == "趋势观察":
            self.trend_parts.append(text)

    def _close_row(self) -> None:
        # 榜单行:# | 项目 | 语言 | 今日新增 | 总星数;表头(th)与列数不符的行忽略
        if len(self._row) < 5 or not _valid_repo_name(self._row_href):
            return
        name = self._row_href
        item = self._by_name.get(name)
        if item is None:
            item = _blank_item(name)
            self._by_name[name] = item
            self.items.append(item)
        item["rank"] = _num(self._row[0])
        if self._row[2] and self._row[2] != "—":
            item["language"] = self._row[2]
        item["stars_today"] = _num(self._row[3].lstrip("+"))
        item["total_stars"] = _num(self._row[4])


def parse_daily(page_html: str) -> dict:
    """解析日报页面 → {trend, items}。items 按名次排序(无榜单表格时按出现顺序补名次)。"""
    parser = _DailyParser()
    parser.feed(page_html)
    parser.close()
    items = parser.items
    if all(item["rank"] is None for item in items):
        for i, item in enumerate(items, 1):
            item["rank"] = i
    else:
        items.sort(key=lambda item: (item["rank"] is None, item["rank"] or 0))
    trend = "\n\n".join(parser.trend_parts)[:800]
    return {"trend": trend, "items": items}


def parse_feed_dates(feed_xml: str) -> list[str]:
    """从 RSS 里取出日报日期(YYYY-MM-DD),最新在前,去重。"""
    dates: list[str] = []
    for block in _ITEM_RE.findall(feed_xml):
        link = _LINK_RE.search(block)
        found = _DATE_RE.search(html.unescape(link.group(1))) if link else None
        if found and found.group(1) not in dates:
            dates.append(found.group(1))
    return sorted(dates, reverse=True)


def _http() -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=30, follow_redirects=True, headers={"User-Agent": "StarDissect/1.0"})


async def fetch_dates(base: str | None = None) -> list[str]:
    """日报日期列表(最新在前)。"""
    base = (base or config.TRENDING_SITE).rstrip("/")
    async with _http() as client:
        r = await client.get(f"{base}/feed.xml")
        r.raise_for_status()
    return parse_feed_dates(r.text)


async def fetch_day(date: str, base: str | None = None) -> dict:
    """某一天的榜单;结果在内存里缓存 TRENDING_CACHE_TTL_SEC,避免反复抓取。"""
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date):
        raise ValueError("日期格式应为 YYYY-MM-DD")
    base = (base or config.TRENDING_SITE).rstrip("/")
    key = (base, date)
    cached = _day_cache.get(key)
    if cached and time.time() - cached[0] < config.TRENDING_CACHE_TTL_SEC:
        return cached[1]
    async with _http() as client:
        r = await client.get(f"{base}/daily/{date}.html")
        if r.status_code == 404:
            raise LookupError(f"没有 {date} 的榜单")
        r.raise_for_status()
    parsed = parse_daily(r.text)
    parsed["date"] = date
    parsed["source_url"] = f"{base}/daily/{date}.html"
    _day_cache[key] = (time.time(), parsed)
    return parsed


def _github_client(token: str | None) -> httpx.AsyncClient:
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "StarDissect/1.0"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return httpx.AsyncClient(headers=headers, timeout=30, follow_redirects=True)


async def import_repos(conn: sqlite3.Connection, full_names: list[str], token: str | None) -> list[str]:
    """把榜单里的仓库加入列表(已存在则跳过);返回新增的仓库名。
    GitHub 上不存在的、被限流的、网络出错的都记日志跳过,不中断其余。"""
    names: list[str] = []
    for raw in full_names:
        name = (raw or "").strip()
        if _valid_repo_name(name) and name.lower() not in [n.lower() for n in names]:
            names.append(name)
    if not names:
        raise ValueError("没有可导入的仓库名")
    if len(names) > config.TRENDING_IMPORT_MAX:
        raise ValueError(f"单次最多导入 {config.TRENDING_IMPORT_MAX} 个仓库")
    added: list[str] = []
    async with _github_client(token) as client:
        for name in names:
            if conn.execute("SELECT 1 FROM repos WHERE full_name=? COLLATE NOCASE", (name,)).fetchone():
                continue  # 已在列表里:不浪费 API 调用
            try:
                r = await client.get(f"https://api.github.com/repos/{name}")
            except httpx.HTTPError as e:
                logger.warning("榜单仓库 %s 拉取失败:%s", name, type(e).__name__)
                continue
            if r.status_code >= 400:
                logger.warning("榜单仓库 %s 拉取失败:HTTP %s", name, r.status_code)
                continue
            d = r.json()
            repo_id = insert_repo(conn, d["id"], d["full_name"], d.get("description"),
                                  d.get("language"), d.get("default_branch"))
            if repo_id is not None:
                added.append(d["full_name"])
    conn.commit()
    logger.info("榜单导入:新增 %s", len(added))
    return added
