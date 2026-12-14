# 刷新仓库列表:我的 star ∪ GitHub Trending(去重)→ 对照已有报告,把缺报告的仓库排进分析队列
# 只增不删:取消 star 不处理;报告由用户手动删除,删掉的仓库若还在这两个来源里,下次刷新会重新生成
import logging
import sqlite3

from app import config
from app.db import insert_task
from app.sync import syncer, trending

logger = logging.getLogger("stardissect.refresh")


def enqueue_missing(conn: sqlite3.Connection) -> int:
    """没有报告、也没有排队/进行中任务的仓库各排一个分析任务;返回排队的数量。"""
    rows = conn.execute(
        """SELECT r.id FROM repos r
           WHERE NOT EXISTS (SELECT 1 FROM report_versions v WHERE v.repo_id=r.id)
             AND NOT EXISTS (SELECT 1 FROM tasks t WHERE t.repo_id=r.id AND t.status IN ('排队','进行'))"""
    ).fetchall()
    for row in rows:
        insert_task(conn, row["id"], config.TASK_TURN_LIMIT, config.TASK_TIME_LIMIT_SEC)
    conn.commit()
    return len(rows)


async def refresh(conn: sqlite3.Connection, token: str) -> dict:
    """一轮刷新:同步 star → 读取 Trending 最新一期 → 补排缺报告的仓库。返回计数。"""
    stars = syncer.apply_stars(conn, await syncer.fetch_stars(token))
    added: list[str] = []
    try:
        dates = await trending.fetch_dates()
        if dates:
            day = await trending.fetch_day(dates[0])
            added = await trending.import_repos(conn, [i["full_name"] for i in day["items"]], token)
    except Exception:  # noqa: BLE001 —— 榜单读不到不影响 star 同步与补排
        logger.exception("Trending 榜单读取失败,本轮跳过")
    queued = enqueue_missing(conn)
    counts = {"stars": stars, "trending": len(added), "queued": queued}
    logger.info("列表刷新:star 新增 %s,榜单新增 %s,排队 %s", stars, len(added), queued)
    return counts
