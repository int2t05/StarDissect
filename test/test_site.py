# 报告阅读站测试(server/app/site.py):真 SQLite + 真静态产物
import pytest

from app import config, site
from app.db import connect

ANCHOR = "a" * 40
MARKDOWN = (
    "# 标题\n\n"
    "## 项目定位\n\n它是一个演示项目。\n\n"
    "## 01 编程语言与代码品味\n\n### 所有权\n\n编译器管内存。\n\n"
    "> [author] 见官方说明 (https://example.com/post, 2026-01-02)\n\n"
    "```mermaid\ngraph LR\n    A[\"探测\"] --> B[\"推算\"]\n```\n\n"
    "## 05 开发工具与工程环境\n\n多渠道分发。\n"
)


@pytest.fixture()
def dist_dir(tmp_path, monkeypatch):
    target = tmp_path / "reports-dist"
    monkeypatch.setattr(config, "reports_site_dist", lambda: target)
    return target


@pytest.fixture()
def db(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "db_path", lambda: tmp_path / "app.db")
    from app.db import init_db

    init_db(tmp_path / "app.db")
    conn = connect(tmp_path / "app.db")
    conn.execute("INSERT INTO repos(id, github_id, full_name, description, language) VALUES (1, 11, 'o/demo', '演示', 'Rust')")
    conn.execute(
        "INSERT INTO report_versions(id, repo_id, commit_anchor, markdown, html, sections_json, meta_json, created_at)"
        " VALUES (10, 1, ?, ?, '', '[]', '{\"tagline\": \"一句话定位\"}', '2026-01-02 03:04:05')",
        (ANCHOR, MARKDOWN),
    )
    conn.commit()
    yield conn
    conn.close()


def test_build_site_writes_static_report_and_assets(db, dist_dir):
    site.build_site(db)

    page = (dist_dir / "o__demo" / "10" / "index.html").read_text(encoding="utf-8")
    assert "o/demo" in page and "aaaaaaa" in page and "一句话定位" in page
    assert 'id="sec-0"' in page and 'class="mermaid"' in page
    assert "example.com/post" not in page and "<details class=\"ev" not in page  # 依据块不渲染
    # 三栏布局:左栏放阅读排版与报告操作,中间宽幅正文,右侧大纲
    assert 'class="rail rail-left"' in page and 'class="rail rail-right"' in page
    assert "data-font-dec" in page and "data-delete-report" in page
    assert 'href="#sec-1"' in page  # 大纲锚点
    # 原理模块标签:只展示本报告涉及的模块(语言、工具),不再展示未涉及的灰块
    assert page.count('class="cover-chip is-on"') == 2
    assert "01 编程语言与代码品味(本报告涉及)" in page and ">语言<" in page and ">工具<" in page
    assert "data-delete-report" in page and 'data-read-toggle aria-pressed="false"' in page
    for asset in ("tokens.css", "shell.css", "site.css", "app.js", "favicon.svg", "vendor/mermaid.min.js"):
        assert (dist_dir / "assets" / asset).is_file(), asset


def test_home_lists_reports_newest_first_without_versions(db, dist_dir):
    db.execute("INSERT INTO repos(id, github_id, full_name) VALUES (2, 22, 'o/other')")
    db.execute(
        "INSERT INTO report_versions(id, repo_id, commit_anchor, markdown, html, sections_json, meta_json, created_at)"
        " VALUES (12, 2, ?, '# 另一份', '', '[]', '{}', '2026-01-03 03:04:05')",
        (ANCHOR,),
    )
    db.execute("INSERT INTO repos(id, github_id, full_name) VALUES (3, 33, 'o/pending')")  # 列表里但还没有报告
    db.commit()

    site.build_site(db)

    home = (dist_dir / "index.html").read_text(encoding="utf-8")
    assert home.index("/reports/o__other/12/") < home.index("/reports/o__demo/10/")
    assert home.count("data-row") == 2 and "o/pending" not in home
    assert "<b>2</b> 篇报告" in home and 'data-read="1"' not in home  # 两份都未读
    assert "data-refresh" in home and "cdn." not in home  # 刷新入口;页面不依赖外部 CDN


def test_rebuild_clears_deleted_reports(db, dist_dir):
    site.build_site(db)
    assert (dist_dir / "o__demo" / "10" / "index.html").is_file()

    db.execute("DELETE FROM report_versions WHERE id=10")
    db.commit()
    site.build_site(db)

    assert not (dist_dir / "o__demo").exists()
    home = (dist_dir / "index.html").read_text(encoding="utf-8")
    assert "还没有报告" in home
    # 空站只留说明与刷新入口:筛选条、计数、检索框都不出现
    assert "listing-head is-hidden" in home and 'class="search is-hidden"' in home
    assert 'data-refresh' in home and "data-listing-count" in home


def test_report_page_pager_links_neighbours(db, dist_dir):
    # 每仓库一份报告:相邻报告属于不同仓库
    db.execute("INSERT INTO repos(id, github_id, full_name) VALUES (2, 22, 'o/older'), (3, 33, 'o/newer')")
    for vid, rid in ((8, 2), (12, 3)):
        db.execute(
            "INSERT INTO report_versions(id, repo_id, commit_anchor, markdown, html, sections_json, meta_json, created_at)"
            " VALUES (?, ?, ?, '# x', '', '[]', '{}', '2026-01-01 00:00:00')",
            (vid, rid, ANCHOR),
        )
    db.commit()
    site.build_site(db)

    middle = (dist_dir / "o__demo" / "10" / "index.html").read_text(encoding="utf-8")
    assert 'href="/reports/o__newer/12/"' in middle and 'href="/reports/o__older/8/"' in middle
    newest = (dist_dir / "o__newer" / "12" / "index.html").read_text(encoding="utf-8")
    assert 'href="/reports/o__demo/10/"' in newest and "/reports/o__older/8/" not in newest


def test_schedule_rebuild_respects_disable_env(monkeypatch):
    monkeypatch.setenv("STARDISSECT_SITE_REBUILD", "0")
    assert not site._guards_ok()
    with pytest.raises(RuntimeError):
        site.rebuild_now()
