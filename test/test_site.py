# 纯 Python 报告阅读站测试(server/app/site.py):真 SQLite + 真静态产物，零 VitePress 依赖
import pytest

from app import config, site
from app.db import connect

ANCHOR = "a" * 40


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
    conn.execute(
        "INSERT INTO repos(id, github_id, full_name, description, status) VALUES (1, 11, 'o/demo', '演示', '可阅读')"
    )
    conn.execute(
        "INSERT INTO report_versions(id, repo_id, version_no, commit_anchor, markdown, html, sections_json, meta_json, created_at)"
        " VALUES (10, 1, 2, ?, '# 标题\n\n## 架构\n\n> [source] core.py:1', '', '[]', '{}', '2026-01-02 03:04:05')",
        (ANCHOR,),
    )
    conn.commit()
    yield conn
    conn.close()


def test_build_site_writes_static_report_and_assets(db, dist_dir):
    site.build_site(db)

    page = (dist_dir / "o__demo" / "10" / "index.html").read_text(encoding="utf-8")
    assert "o/demo" in page
    assert "v2" in page
    assert "aaaaaaa" in page
    assert 'id="sec-0"' in page
    assert "ev-source" in page
    assert (dist_dir / "assets" / "tokens.css").is_file()
    assert (dist_dir / "assets" / "site.css").is_file()
    assert (dist_dir / "assets" / "app.js").is_file()


def test_home_lists_reports_newest_first(db, dist_dir):
    db.execute(
        "INSERT INTO report_versions(id, repo_id, version_no, commit_anchor, markdown, html, sections_json, meta_json, created_at)"
        " VALUES (12, 1, 4, ?, '# 另一份', '', '[]', '{}', '2026-01-03 03:04:05')",
        (ANCHOR,),
    )
    db.commit()

    site.build_site(db)

    home = (dist_dir / "index.html").read_text(encoding="utf-8")
    assert home.index("/reports/o__demo/12/") < home.index("/reports/o__demo/10/")


def test_rebuild_clears_deleted_and_archived_reports(db, dist_dir):
    site.build_site(db)
    assert (dist_dir / "o__demo" / "10" / "index.html").is_file()

    db.execute("UPDATE report_versions SET archived=1 WHERE id=10")
    db.commit()
    site.build_site(db)

    assert not (dist_dir / "o__demo").exists()
    assert "还没有报告" in (dist_dir / "index.html").read_text(encoding="utf-8")


def test_schedule_rebuild_respects_disable_env(monkeypatch):
    monkeypatch.setenv("STARDISSECT_SITE_REBUILD", "0")
    assert not site._guards_ok()
    with pytest.raises(RuntimeError):
        site.rebuild_now()
