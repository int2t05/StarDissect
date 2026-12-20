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


def test_parse_star_list_targets():
    assert syncer.parse_star_list_targets(None) == []
    assert syncer.parse_star_list_targets("  ") == []
    assert syncer.parse_star_list_targets("https://github.com/stars/int2t05/lists/useful") == [("int2t05", "useful")]
    assert syncer.parse_star_list_targets("https://github.com/stars/int2t05/lists/useful/?tab=stars, ai-tools") == [
        ("int2t05", "useful"),
        (None, "ai-tools"),
    ]
    with pytest.raises(ValueError):
        syncer.parse_star_list_targets("https://example.com/stars/u/lists/l")
    with pytest.raises(ValueError):
        syncer.parse_star_list_targets("bad/slug/format")


async def test_fetch_star_list_paginates_via_graphql():
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        import json
        body = json.loads(request.content)
        calls.append(body)
        if "lists(first: 100)" in body["query"]:
            assert body["variables"] == {"login": "int2t05"}
            return httpx.Response(200, json={
                "data": {"user": {"lists": {"nodes": [{"id": "UL_1", "name": "Useful", "slug": "useful"}]}}}
            })
        if body["variables"]["after"] is None:
            return httpx.Response(200, json={
                "data": {"node": {"items": {
                    "pageInfo": {"hasNextPage": True, "endCursor": "c1"},
                    "nodes": [{
                        "databaseId": 101,
                        "nameWithOwner": "o/first",
                        "description": "first",
                        "primaryLanguage": {"name": "Python"},
                        "defaultBranchRef": {"name": "main"},
                        "isFork": False,
                        "isArchived": False,
                    }],
                }}}
            })
        return httpx.Response(200, json={
            "data": {"node": {"items": {
                "pageInfo": {"hasNextPage": False, "endCursor": None},
                "nodes": [{
                    "databaseId": 102,
                    "nameWithOwner": "o/second",
                    "description": None,
                    "primaryLanguage": None,
                    "defaultBranchRef": {"name": "master"},
                    "isFork": False,
                    "isArchived": True,
                }],
            }}}
        })

    items = await syncer.fetch_star_list("tok", "useful", "int2t05", transport=httpx.MockTransport(handler))
    assert len(calls) == 3
    assert [i["repo"]["full_name"] for i in items] == ["o/first", "o/second"]
    assert items[0]["repo"]["language"] == "Python"
    assert items[1]["repo"]["archived"] is True


async def test_fetch_star_list_missing_slug_raises():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={
            "data": {"viewer": {"lists": {"nodes": [{"id": "UL_1", "name": "Other", "slug": "other"}]}}}
        })

    with pytest.raises(RuntimeError, match="未找到 Star List"):
        await syncer.fetch_star_list("tok", "useful", None, transport=httpx.MockTransport(handler))


async def test_refresh_passes_star_list_to_fetch_stars(conn, monkeypatch):
    seen = {}

    async def fake_stars(token, star_list=None):
        seen["token"] = token
        seen["star_list"] = star_list
        return [_star("o/useful", 7)]

    async def fake_dates(base=None):
        return []

    monkeypatch.setattr(syncer, "fetch_stars", fake_stars)
    monkeypatch.setattr(refresh.trending, "fetch_dates", fake_dates)

    result = await refresh.refresh(conn, "tok", "https://github.com/stars/int2t05/lists/useful")
    assert seen == {"token": "tok", "star_list": "https://github.com/stars/int2t05/lists/useful"}
    assert result == {"stars": 1, "trending": 0, "queued": 1, "errors": []}
