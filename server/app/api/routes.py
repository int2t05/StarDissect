# REST API:报告站需要的读写面——刷新列表、条目状态、阅读进度、检索、导出、删除;另有 RSS 与探活
import json
import logging

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from fastapi.responses import PlainTextResponse, RedirectResponse, Response
from feedgen.feed import FeedGenerator

from app import config
from app.db import connect, purge_repo
from app.search import indexer

router = APIRouter(prefix="/api")
public = APIRouter()
logger = logging.getLogger("stardissect.api")


async def get_conn():
    # 每请求独立连接:消除共享连接的事务交错;WAL 下多连接安全
    conn = connect(config.db_path())
    try:
        yield conn
    finally:
        conn.close()


def _flag(conn, key: str) -> str | None:
    row = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return row["value"] if row else None


def _set_flag(conn, key: str, value: str) -> None:
    conn.execute("INSERT INTO settings(key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))
    conn.commit()


# ---------- 刷新仓库列表 ----------

async def _run_refresh(token: str, star_list: str | None = None):
    from app import refresh

    conn = connect(config.db_path())
    result = {"stars": 0, "trending": 0, "queued": 0, "errors": ["刷新失败"]}
    try:
        result = await refresh.refresh(conn, token, star_list)
    except Exception:  # noqa: BLE001 —— 失败记日志,结果里带上原因,标记复位
        logger.exception("刷新列表失败")
    finally:
        _set_flag(conn, "refresh_last", json.dumps(result, ensure_ascii=False))
        _set_flag(conn, "refreshing", "0")
        conn.close()


@router.post("/refresh")
async def start_refresh(bg: BackgroundTasks, conn=Depends(get_conn)):
    """刷新仓库列表:star ∪ Trending 去重后,补排缺报告的仓库。后台执行,进行中重复触发合并。"""
    if _flag(conn, "refreshing") == "1":
        return {"started": True, "merged": True}
    settings = config.load_settings(conn)
    token = settings.get("github_token")
    star_list = settings.get("github_star_list")
    if not token:
        raise HTTPException(400, "未配置 GITHUB_TOKEN")
    _set_flag(conn, "refreshing", "1")
    bg.add_task(_run_refresh, token, star_list)
    return {"started": True, "merged": False}


@router.get("/refresh")
async def refresh_status(conn=Depends(get_conn)):
    """刷新进度:running 是否进行中;last 是上一轮的结果,前端轮询到结束后展示。"""
    last = _flag(conn, "refresh_last")
    return {"running": _flag(conn, "refreshing") == "1", "last": json.loads(last) if last else None}


# ---------- 报告条目 ----------

@router.get("/status")
async def status(conn=Depends(get_conn)):
    """流水线概况:报告数、列表仓库数、排队与进行中的任务数。首页据此显示进度,有新报告时刷新页面。"""

    def count(sql: str) -> int:
        return conn.execute(sql).fetchone()[0]

    return {
        "reports": count("SELECT COUNT(*) FROM report_versions"),
        "repos": count("SELECT COUNT(*) FROM repos"),
        "queued": count("SELECT COUNT(*) FROM tasks WHERE status='排队'"),
        "running": count("SELECT COUNT(*) FROM tasks WHERE status='进行'"),
    }


@router.get("/entries")
async def entries(conn=Depends(get_conn)):
    """报告条目:报告站首页据此把已读/收藏同步成库里的当前状态。"""
    rows = conn.execute(
        "SELECT v.id, v.repo_id, v.read, v.favorited, r.full_name FROM report_versions v"
        " JOIN repos r ON r.id=v.repo_id ORDER BY v.id DESC"
    ).fetchall()
    return [dict(x) for x in rows]


def _report_or_404(conn, report_id: int):
    row = conn.execute(
        "SELECT v.*, r.full_name FROM report_versions v JOIN repos r ON r.id=v.repo_id WHERE v.id=?", (report_id,)
    ).fetchone()
    if row is None:
        raise HTTPException(404, "报告不存在")
    return row


@router.get("/reports/{report_id}/state")
async def get_report_state(report_id: int, conn=Depends(get_conn)):
    row = _report_or_404(conn, report_id)
    return {"read": bool(row["read"]), "favorited": bool(row["favorited"])}


@router.patch("/reports/{report_id}/state")
async def patch_report_state(report_id: int, body: dict, conn=Depends(get_conn)):
    _report_or_404(conn, report_id)
    fields, args = [], []
    for key in ("read", "favorited"):
        if key in body:
            fields.append(f"{key}=?")
            args.append(1 if body[key] else 0)
    if not fields:
        raise HTTPException(422, "无可更新字段")
    conn.execute(f"UPDATE report_versions SET {','.join(fields)} WHERE id=?", (*args, report_id))
    conn.commit()
    return {"ok": True}


@router.delete("/reports/{report_id}")
async def delete_report(report_id: int, conn=Depends(get_conn)):
    """用户手动删除报告:每仓库一份报告,所以连同仓库列表里的对应项一起删掉。"""
    row = _report_or_404(conn, report_id)
    full_name = purge_repo(conn, row["repo_id"])
    conn.commit()
    from app import site

    site.schedule_rebuild()
    return {"ok": True, "removed": full_name}


@router.get("/reports/{report_id}/export")
async def export_report(report_id: int, conn=Depends(get_conn)):
    row = _report_or_404(conn, report_id)
    meta = f"---\nrepo: {row['full_name']}\ngenerated_at: {row['created_at']}\n---\n\n"
    return PlainTextResponse(
        meta + row["markdown"],
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{row["full_name"].replace("/", "__")}.md"'},
    )


# ---------- 阅读进度(高水位防回退) ----------

def _parse_anchor(text: str) -> tuple[int, float]:
    try:
        s, t = str(text).split("/")
        return int(s), float(t)
    except (ValueError, AttributeError):
        return 0, 0.0


@router.get("/reports/{report_id}/progress")
async def get_progress(report_id: int, conn=Depends(get_conn)):
    row = conn.execute("SELECT * FROM reading_progress WHERE report_version_id=?", (report_id,)).fetchone()
    if row is None:
        return {"anchor_seq": 0, "top_percent": 0, "bottom_percent": 0}
    seq, top = _parse_anchor(row["anchor"])
    return {"anchor_seq": seq, "top_percent": top, "bottom_percent": row["bottom_percent"],
            "highest_anchor": row["highest_anchor"]}


@router.put("/reports/{report_id}/progress")
async def put_progress(report_id: int, body: dict, conn=Depends(get_conn)):
    seq, top, bottom = int(body["anchor_seq"]), float(body["top_percent"]), float(body["bottom_percent"])
    old = conn.execute("SELECT * FROM reading_progress WHERE report_version_id=?", (report_id,)).fetchone()
    old_seq = _parse_anchor(old["anchor"])[0] if old and old["anchor"] else 0
    if old and (seq, top) <= (old_seq, old["top_percent"]):
        return {"ok": True, "kept": True}  # 旧位置不回退
    highest = old["highest_anchor"] if old and old["highest_anchor"] else "0/0"
    if (seq, top) > _parse_anchor(highest):
        highest = f"{seq}/{top}"
    conn.execute(
        "INSERT INTO reading_progress(report_version_id, anchor, top_percent, bottom_percent, highest_anchor)"
        " VALUES (?,?,?,?,?)"
        " ON CONFLICT(report_version_id) DO UPDATE SET anchor=excluded.anchor, top_percent=excluded.top_percent,"
        " bottom_percent=excluded.bottom_percent, highest_anchor=excluded.highest_anchor, updated_at=datetime('now')",
        (report_id, f"{seq}/{top}", top, bottom, highest),
    )
    conn.commit()
    return {"ok": True}


# ---------- 检索 / 报告站 / RSS ----------

@router.get("/search")
async def search(q: str, limit: int = 20, conn=Depends(get_conn)):
    if not q.strip():
        return []
    return indexer.search(conn, q, limit=min(limit, config.SEARCH_MAX_LIMIT))


@router.post("/site/rebuild")
async def rebuild_site():
    from app import site

    site.schedule_rebuild()
    return {"started": True}


@public.get("/healthz")
async def healthz(conn=Depends(get_conn)):
    conn.execute("SELECT 1").fetchone()  # 探活:库可读即健康
    return {"ok": True}


@public.get("/rss.xml")
async def rss(conn=Depends(get_conn)):
    fg = FeedGenerator()
    fg.id("stardissect")
    fg.title("星剖报告")
    fg.link(href="/rss.xml")
    rows = conn.execute(
        """SELECT v.id, v.meta_json, r.full_name, s.text_content
           FROM report_versions v JOIN repos r ON r.id=v.repo_id
           LEFT JOIN report_sections s ON s.report_version_id=v.id AND s.seq=0
           ORDER BY v.id DESC LIMIT 50"""
    ).fetchall()
    for row in rows:
        e = fg.add_entry()
        e.id(f"/report/{row['id']}")  # guid 不变:订阅端不因站点改版重复推送
        e.title(row["full_name"])
        e.link(href=f"/reports/{row['full_name'].replace('/', '__')}/{row['id']}/")
        e.description(json.loads(row["meta_json"] or "{}").get("tagline") or (row["text_content"] or "")[:200])
    return Response(content=fg.atom_str(pretty=True), media_type="application/atom+xml")


@public.get("/")
async def root():
    return RedirectResponse("/reports/")
