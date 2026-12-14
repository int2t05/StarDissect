# Trending 榜单测试:日报页面解析(新旧两种版式)、RSS 日期、导入(HTTP 走 httpx.MockTransport)
import httpx
import pytest

from app.db import connect, init_db
from app.sync import trending

# 新版式(auto-trend 2026-12-15 起):趋势观察在前,榜单表格给出名次,项目详情带字段
NEW_PAGE = """<main class="report-main">
<header class="report-header"><p class="report-kicker">GitHub Trending 日报</p><p class="report-meta">星期一 · 第 208 期</p></header>
<div class="report-body" id="report-body">
<h2 id="概览">概览</h2>
<p>今日共收录 <strong>2</strong> 个 GitHub Trending 项目。</p>
<h2 id="趋势观察">趋势观察</h2>
<p>今天榜单上的项目都在给编码 Agent 打补丁。</p>
<p>第二个观察。</p>
<h2 id="今日榜单">今日榜单</h2>
<table>
<thead><tr><th style="text-align: right">#</th><th>项目</th><th>语言</th><th style="text-align: right">今日新增</th><th style="text-align: right">总星数</th></tr></thead>
<tbody>
<tr><td style="text-align: right">1</td><td><a href="https://github.com/AlexsJones/llmfit">AlexsJones/llmfit</a></td><td>Rust</td><td style="text-align: right">+202</td><td style="text-align: right">40,248</td></tr>
<tr><td style="text-align: right">2</td><td><a href="https://github.com/abhinavxd/libredesk">abhinavxd/libredesk</a></td><td>Go</td><td style="text-align: right">+134</td><td style="text-align: right">4,265</td></tr>
</tbody>
</table>
<h2 id="项目详情">项目详情</h2>
<h3 id="alexsjonesllmfit"><a href="https://github.com/AlexsJones/llmfit">AlexsJones/llmfit</a></h3>
<p><code class="language-plaintext highlighter-rouge">Rust</code> <span class="star" aria-hidden="true">★</span> +202 今日新增 · 40,248 总星数</p>
<blockquote><p>探测本机硬件,为开源大模型匹配量化版本。</p></blockquote>
<p class="field-label"><strong>亮点</strong></p>
<ul><li>把能不能跑拆成可计算项。</li></ul>
<hr />
<h3 id="abhinavxdlibredesk"><a href="https://github.com/abhinavxd/libredesk">abhinavxd/libredesk</a></h3>
<p><code>Go</code> ★ +134 今日新增 · 4,265 总星数</p>
<blockquote><p>开源客服系统。</p></blockquote>
</div>
<nav class="report-pager"><a href="/auto-trend/daily/2026-12-13.html">上一期</a></nav>
</main>
<footer class="site-footer"><p>Auto-Trend · 每日 GitHub Trending 项目分析</p><p>RSS · GitHub</p></footer>
"""

# 旧版式(2026-12-14 及更早):没有榜单表格,趋势观察在文末,后面紧跟页脚
OLD_PAGE = """<main class="report-main">
<div class="report-body" id="report-body">
<h2 id="概览">概览</h2>
<p>今日共收录 <strong>2</strong> 个项目。</p>
<h2 id="项目详情">项目详情</h2>
<h3 id="a"><a href="https://github.com/o/a">o/a</a></h3>
<p><code>Python</code> ★ +1,234 今日新增 · 100,000 总星数</p>
<blockquote><p>项目 A 的摘要。</p></blockquote>
<h3 id="b"><a href="https://github.com/o/b">o/b</a></h3>
<p><code>TypeScript</code> ★ +12 今日新增 · 3,000 总星数</p>
<blockquote><p>项目 B 的摘要。</p></blockquote>
<h3 id="小结">小结</h3>
<p>这不是项目。</p>
<h2 id="趋势观察">趋势观察</h2>
<p>旧版式的趋势观察在文末。</p>
</div>
</main>
<footer class="site-footer"><p>Auto-Trend · 每日 GitHub Trending 项目分析</p><p>RSS · GitHub</p></footer>
"""

FEED = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel>
<title>Auto-Trend GitHub Trending 日报</title><link>https://int2t05.github.io/auto-trend/</link>
<item><title>GitHub Trending 日报 · 2026-12-14</title><link>https://int2t05.github.io/auto-trend/daily/2026-12-14.html</link></item>
<item><title>GitHub Trending 日报 · 2026-12-13</title><link>https://int2t05.github.io/auto-trend/daily/2026-12-13.html</link></item>
<item><title>GitHub Trending 日报 · 2026-12-14</title><link>https://int2t05.github.io/auto-trend/daily/2026-12-14.html</link></item>
</channel></rss>
"""


@pytest.fixture(autouse=True)
def clear_cache():
    trending._day_cache.clear()
    yield
    trending._day_cache.clear()


@pytest.fixture()
def conn(tmp_path):
    db = tmp_path / "app.db"
    init_db(db)
    return connect(db)


def test_parse_daily_new_layout_uses_table_rank():
    out = trending.parse_daily(NEW_PAGE)
    assert [i["full_name"] for i in out["items"]] == ["AlexsJones/llmfit", "abhinavxd/libredesk"]
    first = out["items"][0]
    assert first == {
        "rank": 1, "full_name": "AlexsJones/llmfit", "url": "https://github.com/AlexsJones/llmfit",
        "language": "Rust", "stars_today": 202, "total_stars": 40248,
        "summary": "探测本机硬件,为开源大模型匹配量化版本。",
    }
    assert out["items"][1]["rank"] == 2 and out["items"][1]["stars_today"] == 134
    # 趋势观察只取该小节的段落,页脚与导航不混进来
    assert out["trend"] == "今天榜单上的项目都在给编码 Agent 打补丁。\n\n第二个观察。"


def test_parse_daily_old_layout_orders_by_appearance():
    out = trending.parse_daily(OLD_PAGE)
    assert [(i["rank"], i["full_name"]) for i in out["items"]] == [(1, "o/a"), (2, "o/b")]
    assert out["items"][0]["language"] == "Python" and out["items"][0]["stars_today"] == 1234
    assert out["items"][0]["total_stars"] == 100000 and out["items"][1]["summary"] == "项目 B 的摘要。"
    assert out["trend"] == "旧版式的趋势观察在文末。"


def test_parse_daily_tolerates_missing_meta_and_scripts():
    page = (
        '<h2>项目详情</h2><h3><a href="https://github.com/o/x">o/x</a></h3>'
        "<p>没有星数行</p><script>var a = '<h2>趋势观察</h2><p>脚本里的假段落</p>';</script>"
        "<h2>趋势观察</h2><p>真段落</p>"
    )
    out = trending.parse_daily(page)
    assert len(out["items"]) == 1
    assert out["items"][0]["stars_today"] is None and out["items"][0]["language"] == "没有星数行"
    assert out["trend"] == "真段落"


def test_parse_feed_dates_newest_first_and_unique():
    assert trending.parse_feed_dates(FEED) == ["2026-12-14", "2026-12-13"]
    assert trending.parse_feed_dates("<rss><channel></channel></rss>") == []


async def test_fetch_dates_and_day_with_cache(monkeypatch):
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        if request.url.path == "/feed.xml":
            return httpx.Response(200, text=FEED)
        if request.url.path == "/daily/2026-12-14.html":
            return httpx.Response(200, text=NEW_PAGE)
        return httpx.Response(404)

    monkeypatch.setattr(trending, "_http", lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    assert await trending.fetch_dates("https://example.test") == ["2026-12-14", "2026-12-13"]
    day = await trending.fetch_day("2026-12-14", "https://example.test")
    assert day["date"] == "2026-12-14" and day["source_url"].endswith("/daily/2026-12-14.html")
    assert len(day["items"]) == 2
    await trending.fetch_day("2026-12-14", "https://example.test")
    assert calls.count("/daily/2026-12-14.html") == 1  # 第二次走缓存
    with pytest.raises(LookupError):
        await trending.fetch_day("2026-12-13", "https://example.test")
    with pytest.raises(ValueError):
        await trending.fetch_day("2026/12/14", "https://example.test")


async def test_import_repos_adds_new_and_skips_existing(conn, monkeypatch):
    conn.execute("INSERT INTO repos(id, github_id, full_name) VALUES (1, 9, 'o/c')")
    conn.commit()
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        if request.url.path == "/repos/o/a":
            return httpx.Response(200, json={"id": 5, "full_name": "o/a", "description": "d", "language": "Rust", "default_branch": "main"})
        if request.url.path == "/repos/o/b":
            return httpx.Response(404)
        return httpx.Response(403)

    monkeypatch.setattr(trending, "_github_client", lambda token: httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    added = await trending.import_repos(conn, ["o/a", "o/a", "O/C", "o/b", "o/limit", "不是仓库"], "t")

    assert added == ["o/a"]
    # 已在库的不浪费 API 调用;无效名不请求;不存在与被限流的跳过
    assert seen == ["/repos/o/a", "/repos/o/b", "/repos/o/limit"]
    row = conn.execute("SELECT github_id, language FROM repos WHERE full_name='o/a'").fetchone()
    assert (row["github_id"], row["language"]) == (5, "Rust")
    assert conn.execute("SELECT COUNT(*) FROM repos").fetchone()[0] == 2


async def test_import_repos_rejects_empty_and_oversized(conn):
    with pytest.raises(ValueError, match="没有可导入"):
        await trending.import_repos(conn, ["不是仓库", "../etc"], None)
    with pytest.raises(ValueError, match="单次最多"):
        await trending.import_repos(conn, [f"o/r{i}" for i in range(trending.config.TRENDING_IMPORT_MAX + 1)], None)
