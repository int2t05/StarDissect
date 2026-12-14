# 任务队列测试:完成、限额、异常、自动重排、启动恢复(执行器注入,无 LLM)
import pytest

from app.db import connect, init_db, insert_task, purge_repo
from app.tasks import queue


@pytest.fixture()
def conn(tmp_path):
    db = tmp_path / "app.db"
    init_db(db)
    c = connect(db)
    c.execute("INSERT INTO repos(id, full_name) VALUES (1, 'o/r')")
    c.execute("INSERT INTO repos(id, full_name) VALUES (2, 'o/r2')")
    c.commit()
    return c


def _ok(task_id):
    return ("ok", 1)


def test_step_runs_to_completion(conn):
    insert_task(conn, 1, 30, 1800)
    conn.commit()
    assert queue.step(conn, _ok) is True
    row = conn.execute("SELECT status, fail_reason, finished_at FROM tasks").fetchone()
    assert (row["status"], row["fail_reason"]) == ("完成", None) and row["finished_at"]
    assert queue.step(conn, _ok) is False  # 队列空了


def test_limited_archives_failed_with_reason(conn):
    insert_task(conn, 1, 30, 1800)
    conn.commit()

    def limited(task_id):
        raise queue.TaskLimited("任务超时")

    queue.step(conn, limited)
    row = conn.execute("SELECT status, fail_reason FROM tasks").fetchone()
    assert (row["status"], row["fail_reason"]) == ("失败", "任务超时")
    assert conn.execute("SELECT COUNT(*) c FROM tasks").fetchone()["c"] == 1  # 非网络类不重排


def test_network_failure_auto_requeues(conn):
    insert_task(conn, 1, 30, 1800)
    conn.commit()

    def boom(task_id):
        raise RuntimeError("仓库快照获取失败:ConnectError")

    queue.step(conn, boom)
    rows = conn.execute("SELECT status, turn_limit, auto_retries, fail_reason FROM tasks ORDER BY id").fetchall()
    assert [(r["status"], r["turn_limit"], r["auto_retries"]) for r in rows] == [("失败", 30, 0), ("排队", 30, 1)]
    assert "仓库快照获取失败" in rows[0]["fail_reason"]


def test_turn_limit_failure_escalates_budget(conn):
    # 轮次上限 → 预算加倍自动重排一次(封顶 160)
    insert_task(conn, 1, 80, 1800)
    conn.commit()

    def capped(task_id):
        raise queue.TaskLimited("轮次上限")

    queue.step(conn, capped)
    nxt = conn.execute("SELECT turn_limit, auto_retries FROM tasks WHERE status='排队'").fetchone()
    assert nxt["turn_limit"] == 160 and nxt["auto_retries"] == 1


def test_repo_removed_during_run_is_not_requeued(conn):
    # 任务执行期间用户删除了报告:仓库与任务一并删除,失败后不重排
    insert_task(conn, 1, 30, 1800)
    conn.commit()

    def gone(task_id):
        purge_repo(conn, 1)
        conn.commit()
        raise RuntimeError("仓库快照获取失败:ConnectError")

    queue.step(conn, gone)
    assert conn.execute("SELECT COUNT(*) c FROM tasks").fetchone()["c"] == 0
    assert conn.execute("SELECT COUNT(*) c FROM repos").fetchone()["c"] == 1  # 另一个仓库不受影响


def test_fifo_order(conn):
    insert_task(conn, 2, 30, 1800)
    insert_task(conn, 1, 30, 1800)
    conn.commit()
    seen = []

    def record(task_id):
        seen.append(conn.execute("SELECT repo_id FROM tasks WHERE id=?", (task_id,)).fetchone()["repo_id"])

    queue.step(conn, record)
    queue.step(conn, record)
    assert seen == [2, 1]


def test_recover_marks_running_as_interrupted(conn):
    insert_task(conn, 1, 30, 1800)
    conn.execute("UPDATE tasks SET status='进行', started_at='2026-10-09'")
    conn.commit()
    assert queue.recover(conn) == 1
    row = conn.execute("SELECT status, fail_reason FROM tasks").fetchone()
    assert (row["status"], row["fail_reason"]) == ("中断", "服务重启中断")
