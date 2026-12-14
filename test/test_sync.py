# 列表刷新测试:star 入列(只增不删)、补排缺报告的仓库、一轮刷新串起 star 与 Trending
import httpx
import pytest

from app import refresh
from app.db import connect, init_db, insert_report, insert_repo
from app.sync import syncer


@pytest.fixture()
def conn(tmp_path):
    db = tmp_path / "app.db"
    init_db(db)
    return connect(db)


def _star(full_name, github_id, fork=False, archived=False):
    return {"starred_at": "2026-10-01T00:00:00Z", "repo": {
        "id": github_id, "full_name": full_name, "fork": fork, "archived": archived,
        "description": "d", "language": "Python", "default_branch": "main"}}


def test_apply_stars_adds_new_and_skips_fork_archived(conn):
    assert syncer.apply_stars(conn, [_star("o/a", 1), _star("o/f", 2, fork=True), _star("o/x", 3, archived=True)]) == 1
    rows = conn.execute("SELECT full_name, github_id, language FROM repos").fetchall()
    assert [(r["full_name"], r["github_id"], r["language"]) for r in rows] == [("o/a", 1, "Python")]


def test_apply_stars_dedupes_and_never_removes(conn):
    # 取消 star 不删任何东西:第二轮列表里没有 o/b,它仍在列表里
    assert syncer.apply_stars(conn, [_star("o/a", 1), _star("o/b", 2)]) == 2
    assert syncer.apply_stars(conn, [_star("o/a", 1)]) == 0
    assert {r[0] for r in conn.execute("SELECT full_name FROM repos")} == {"o/a", "o/b"}


def test_enqueue_missing_only_queues_repos_without_report(conn):
    insert_repo(conn, 1, "o/done", None, None, "main")
    insert_report(conn, 1, None, "a", "# md", "<p/>", "[]", "{}")
    insert_repo(conn, 2, "o/todo", None, None, "main")
    insert_repo(conn, 3, "o/running", None, None, "main")
    conn.execute("INSERT INTO tasks(repo_id, status, turn_limit, time_limit_sec) VALUES (3, '进行', 80, 1800)")
    conn.commit()

    assert refresh.enqueue_missing(conn) == 1
    queued = conn.execute("SELECT repo_id FROM tasks WHERE status='排队'").fetchall()
    assert [r["repo_id"] for r in queued] == [2]
    assert refresh.enqueue_missing(conn) == 0  # 已在排队的不重复排


async def test_refresh_merges_stars_and_trending(conn, monkeypatch):
    async def fake_stars(token):
        return [_star("o/star", 1)]

    async def fake_dates(base=None):
        return ["2026-12-14"]

    async def fake_day(date, base=None):
        return {"items": [{"full_name": "o/trend", "language": "Go", "summary": "s"}]}

    monkeypatch.setattr(syncer, "fetch_stars", fake_stars)
    monkeypatch.setattr(refresh.trending, "fetch_dates", fake_dates)
    monkeypatch.setattr(refresh.trending, "fetch_day", fake_day)

    assert await refresh.refresh(conn, "t") == {"stars": 1, "trending": 1, "queued": 2, "errors": []}
    assert {r[0] for r in conn.execute("SELECT full_name FROM repos")} == {"o/star", "o/trend"}


async def test_refresh_survives_trending_failure(conn, monkeypatch):
    async def fake_stars(token):
        return [_star("o/star", 1)]

    async def boom(base=None):
        raise httpx.ConnectError("连不上")

    monkeypatch.setattr(syncer, "fetch_stars", fake_stars)
    monkeypatch.setattr(refresh.trending, "fetch_dates", boom)

    result = await refresh.refresh(conn, "t")
    assert (result["stars"], result["trending"], result["queued"]) == (1, 0, 1)
    assert result["errors"] and "Trending" in result["errors"][0]  # 失败原因回传给前端展示


async def test_refresh_survives_star_failure(conn, monkeypatch):
    async def boom(token):
        raise httpx.ConnectError("连不上")

    async def fake_dates(base=None):
        return ["2026-12-14"]

    async def fake_day(date, base=None):
        return {"items": [{"full_name": "o/trend", "language": "Go", "summary": "s"}]}

    monkeypatch.setattr(syncer, "fetch_stars", boom)
    monkeypatch.setattr(refresh.trending, "fetch_dates", fake_dates)
    monkeypatch.setattr(refresh.trending, "fetch_day", fake_day)

    result = await refresh.refresh(conn, "t")
    assert (result["stars"], result["trending"], result["queued"]) == (0, 1, 1)
    assert result["errors"] and "star" in result["errors"][0]


def test_star_sync_backfills_github_id_of_trending_repo(conn):
    # 榜单导入的仓库没有 github_id;被 star 时补上,之后按 github_id 也能去重
    refresh.trending.import_repos(conn, [{"full_name": "o/trend", "language": "Go", "summary": "s"}])
    assert syncer.apply_stars(conn, [_star("o/trend", 42)]) == 0
    assert conn.execute("SELECT github_id FROM repos WHERE full_name='o/trend'").fetchone()["github_id"] == 42
    assert syncer.apply_stars(conn, [_star("o/trend", 42)]) == 0
