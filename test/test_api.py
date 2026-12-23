# API 测试:真实 app + 真实 SQLite(tmp 数据目录),httpx ASGI 直连,无 mock
import pytest
from httpx import ASGITransport, AsyncClient

from app.db import connect
from app.main import create_app


@pytest.fixture()
async def client(tmp_path):
    app = create_app(data_dir=str(tmp_path / "data"), workers=False)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://t") as c, app.router.lifespan_context(app):
        conn = connect(tmp_path / "data" / "app.db")
        yield c, conn
        conn.close()


async def _seed_report(conn):
    from app.agents import runner
    from app.agents.runner import ReportDraft, Section
    from app.search import indexer

    conn.execute("INSERT INTO repos(id, github_id, full_name, description) VALUES (1, 11, 'o/demo', '演示')")
    indexer.index_repo(conn, 1)  # 真实流程里由入列时建索引
    conn.commit()
    draft = ReportDraft(
        tagline="一句话定位",
        sections=[Section(title="项目定位", body="模块边界清晰。\n\n> [author] 见官方说明 (https://example.com/doc, 2026-12-14)")],
    )
    return runner.persist_report(conn, 1, task_id=None, commit_anchor="a" * 40, draft=draft)


async def test_refresh_requires_token_and_runs_in_background(client, monkeypatch):
    from app import refresh

    c, conn = client
    assert (await c.post("/api/refresh")).status_code == 400  # 未配 GITHUB_TOKEN
    conn.execute("INSERT INTO settings(key, value) VALUES ('github_token', 't')")
    conn.commit()
    calls = []

    async def fake_refresh(conn_, token, star_list=None):
        calls.append(token)
        return {"stars": 1, "trending": 0, "queued": 1, "errors": []}

    monkeypatch.setattr(refresh, "refresh", fake_refresh)
    assert (await c.post("/api/refresh")).json() == {"started": True, "merged": False}
    assert calls == ["t"]  # 后台任务已执行(ASGI 测试里随响应一起跑完,结束后标记已复位)
    assert (await c.get("/api/refresh")).json() == {
        "running": False, "last": {"stars": 1, "trending": 0, "queued": 1, "errors": []},
    }
    conn.execute("UPDATE settings SET value='1' WHERE key='refreshing'")
    conn.commit()
    assert (await c.post("/api/refresh")).json() == {"started": True, "merged": True}  # 进行中重复触发合并
    assert calls == ["t"]


async def test_status_counts_pipeline(client):
    c, conn = client
    assert (await c.get("/api/status")).json() == {"reports": 0, "repos": 0, "queued": 0, "running": 0}
    report_id = await _seed_report(conn)
    conn.execute("INSERT INTO repos(id, github_id, full_name) VALUES (2, 22, 'o/pending')")
    conn.execute("INSERT INTO tasks(repo_id, status, turn_limit, time_limit_sec) VALUES (2, '排队', 80, 1800)")
    conn.commit()
    assert (await c.get("/api/status")).json() == {"reports": 1, "repos": 2, "queued": 1, "running": 0}
    assert report_id


async def test_entries_and_state(client):
    c, conn = client
    report_id = await _seed_report(conn)
    r = await c.get("/api/entries")
    assert r.json() == [{"id": report_id, "repo_id": 1, "read": 0, "favorited": 0, "full_name": "o/demo"}]
    assert (await c.get(f"/api/reports/{report_id}/state")).json() == {"read": False, "favorited": False}

    assert (await c.patch(f"/api/reports/{report_id}/state", json={"read": True, "favorited": True})).status_code == 200
    assert (await c.get(f"/api/reports/{report_id}/state")).json() == {"read": True, "favorited": True}
    assert (await c.patch(f"/api/reports/{report_id}/state", json={})).status_code == 422
    assert (await c.get("/api/reports/999/state")).status_code == 404


async def test_delete_report_removes_repo_from_list(client):
    # 用户手动删除报告:报告、章节、进度、检索与仓库列表里的对应项一起消失
    c, conn = client
    report_id = await _seed_report(conn)
    await c.put(f"/api/reports/{report_id}/progress", json={"anchor_seq": 1, "top_percent": 10, "bottom_percent": 10})
    assert (await c.get("/api/search", params={"q": "模块边界"})).json()

    r = await c.delete(f"/api/reports/{report_id}")
    assert r.status_code == 200 and r.json() == {"ok": True, "removed": "o/demo"}
    for table in ("repos", "report_versions", "report_sections", "report_fts", "reading_progress", "repo_fts"):
        assert conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0, table
    assert (await c.get("/api/entries")).json() == []
    assert (await c.get("/api/search", params={"q": "模块边界"})).json() == []
    assert (await c.delete(f"/api/reports/{report_id}")).status_code == 404


async def test_export_and_rss(client):
    c, conn = client
    report_id = await _seed_report(conn)
    r = await c.get(f"/api/reports/{report_id}/export")
    assert r.text.startswith("---\nrepo: o/demo\ngenerated_at: ")  # 元信息
    assert "## 项目定位" in r.text and "[author]" in r.text  # 证据块保留
    assert 'filename="o__demo.md"' in r.headers["content-disposition"]  # 不再有版本号
    r = await c.get("/rss.xml")
    assert r.status_code == 200 and b"<entry>" in r.content and b"o/demo" in r.content


async def test_progress_high_water(client):
    c, conn = client
    report_id = await _seed_report(conn)
    assert (await c.put(f"/api/reports/{report_id}/progress", json={"anchor_seq": 1, "top_percent": 50, "bottom_percent": 60})).json()["ok"] is True
    # 旧位置不回退
    r = await c.put(f"/api/reports/{report_id}/progress", json={"anchor_seq": 0, "top_percent": 10, "bottom_percent": 20})
    assert r.json().get("kept") is True
    assert (await c.get(f"/api/reports/{report_id}/progress")).json()["anchor_seq"] == 1


async def test_search_endpoint(client):
    c, conn = client
    await _seed_report(conn)
    hits = (await c.get("/api/search", params={"q": "模块边界"})).json()
    assert {h["kind"] for h in hits} == {"report"}  # 报告章节命中
    assert {h["kind"] for h in (await c.get("/api/search", params={"q": "demo"})).json()} == {"repo"}  # 仓库名命中
    assert (await c.get("/api/search", params={"q": "  "})).json() == []


async def test_report_site_assets_require_revalidation(tmp_path, monkeypatch):
    # 报告站静态文件必须带 Cache-Control: no-cache:否则浏览器按启发式把旧站的 CSS/JS 缓存一天,换版后样式不更新
    from app import config

    (tmp_path / "dist" / "assets").mkdir(parents=True)
    (tmp_path / "dist" / "assets" / "site.css").write_text("body{}", encoding="utf-8")
    monkeypatch.setattr(config, "reports_site_dist", lambda: tmp_path / "dist")
    app = create_app(data_dir=str(tmp_path / "data"), workers=False)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
        r = await c.get("/reports/assets/site.css")
        assert r.status_code == 200 and r.text == "body{}"
        assert r.headers["cache-control"] == "no-cache" and r.headers["etag"]
        r = await c.get("/reports/assets/site.css", headers={"If-None-Match": r.headers["etag"]})
        assert r.status_code == 304  # 校验命中:不传正文,但浏览器会更新缓存


async def test_healthz_and_root_redirect(client):
    c, _ = client
    assert (await c.get("/healthz")).json() == {"ok": True}  # 探活:库可读即健康
    r = await c.get("/")
    assert r.status_code == 307 and r.headers["location"] == "/reports/"  # 根路径进阅读站
