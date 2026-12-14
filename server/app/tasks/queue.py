# 任务队列:tasks 表即持久层;step() 消费一个任务,服务循环驱动
# 没有人工干预入口:失败自动重排(网络类 / 轮次上限),仍失败则等下次刷新列表时重新排队
import asyncio
import logging
import sqlite3
from datetime import datetime, timezone

from app import config
from app.db import insert_task

logger = logging.getLogger("stardissect.queue")


class TaskLimited(Exception):
    """触达轮次/时限上限或流程性终止;统一归「失败」"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def recover(conn: sqlite3.Connection) -> int:
    """启动恢复:崩溃残留的「进行」→「中断」;中断的任务没有报告,下次刷新会重新排队。"""
    cur = conn.execute("UPDATE tasks SET status='中断', fail_reason='服务重启中断' WHERE status='进行'")
    conn.commit()
    return cur.rowcount


def step(conn: sqlite3.Connection, executor) -> bool:
    """消费一个任务;executor(task_id) 在独立线程/连接里执行分析。有任务返回 True。"""
    task = conn.execute("SELECT * FROM tasks WHERE status='排队' ORDER BY id LIMIT 1").fetchone()
    if task is None:
        return False
    conn.execute("UPDATE tasks SET status='进行', started_at=? WHERE id=?", (_now(), task["id"]))
    conn.commit()
    try:
        executor(task["id"])
        status, reason = "完成", None
    except TaskLimited as e:
        status, reason = "失败", str(e)
    except asyncio.CancelledError:
        status, reason = "失败", "服务停机"
    except Exception as e:  # noqa: BLE001 —— 归档为失败,原因入 fail_reason 与日志
        logger.exception("任务执行异常 id=%s", task["id"])
        status, reason = "失败", f"{type(e).__name__}: {e}"
    conn.execute(
        "UPDATE tasks SET status=?, fail_reason=?, finished_at=? WHERE id=?",
        (status, reason, _now(), task["id"]),
    )
    # 失败自愈:网络类(快照/模型网关)原预算重排,轮次上限预算加倍重排,各至多 TASK_AUTO_RETRY_MAX 次。
    # 仓库已不存在(任务执行期间被删除)时不重排。
    network_hit = status == "失败" and reason and any(
        marker in reason for marker in ("仓库快照获取失败", "ModelHTTPError", "ModelAPIError")
    )
    turn_capped = status == "失败" and reason == "轮次上限" and task["turn_limit"] < config.TASK_TURN_ESCALATE_CAP
    alive = conn.execute("SELECT 1 FROM repos WHERE id=?", (task["repo_id"],)).fetchone()
    if alive and task["auto_retries"] < config.TASK_AUTO_RETRY_MAX and (network_hit or turn_capped):
        new_limit = min(task["turn_limit"] * 2, config.TASK_TURN_ESCALATE_CAP) if turn_capped else task["turn_limit"]
        insert_task(conn, task["repo_id"], new_limit, task["time_limit_sec"], auto_retries=task["auto_retries"] + 1)
        logger.info("失败自动重排 repo=%s 第 %s/%s 次", task["repo_id"], task["auto_retries"] + 1, config.TASK_AUTO_RETRY_MAX)
    conn.commit()
    logger.info("任务归档 id=%s repo=%s status=%s reason=%s", task["id"], task["repo_id"], status, reason)
    return True
