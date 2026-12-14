# 数据层测试:真实建库,验证表结构、WAL、去重、删除路径与存量库兼容;无 mock
import sqlite3

import pytest

from app.db import connect, init_db, insert_repo, insert_report, insert_task, purge_repo


@pytest.fixture()
def db_path(tmp_path):
    return tmp_path / "app.db"


# v1.0 的表结构:多出来的列与约束都在,写入时必须兼容
_LEGACY_SCHEMA = """
CREATE TABLE repos (
    id INTEGER PRIMARY KEY, github_id INTEGER UNIQUE, full_name TEXT NOT NULL,
    description TEXT, language TEXT, default_branch TEXT,
    status TEXT NOT NULL DEFAULT '已收录',
    excluded INTEGER NOT NULL DEFAULT 0, unstarred INTEGER NOT NULL DEFAULT 0, archived INTEGER NOT NULL DEFAULT 0,
    behind_count INTEGER, behind_checked_at TEXT, behind_anchor TEXT,
    starred_at TEXT, created_at TEXT NOT NULL DEFAULT (datetime('now')), updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE tasks (
    id INTEGER PRIMARY KEY, repo_id INTEGER NOT NULL REFERENCES repos(id),
    kind TEXT NOT NULL, status TEXT NOT NULL, priority INTEGER NOT NULL DEFAULT 100,
    turn_limit INTEGER NOT NULL, time_limit_sec INTEGER NOT NULL,
    auto_retries INTEGER NOT NULL DEFAULT 0, started_at TEXT, finished_at TEXT, fail_reason TEXT
);
CREATE TABLE report_versions (
    id INTEGER PRIMARY KEY, repo_id INTEGER NOT NULL REFERENCES repos(id),
    version_no INTEGER NOT NULL, task_id INTEGER REFERENCES tasks(id), commit_anchor TEXT NOT NULL,
    markdown TEXT NOT NULL DEFAULT '', html TEXT NOT NULL, sections_json TEXT NOT NULL,
    meta_json TEXT NOT NULL DEFAULT '{}', read INTEGER NOT NULL DEFAULT 0, favorited INTEGER NOT NULL DEFAULT 0,
    archived INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE (repo_id, version_no)
);
"""


def test_init_db_creates_tables_and_wal(db_path):
    init_db(db_path)
    conn = sqlite3.connect(db_path)
    names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    conn.close()
    assert {"repos", "tasks", "report_versions", "report_sections", "reading_progress", "settings"} <= names
    assert mode.lower() == "wal" and version == 6


def test_init_db_idempotent(db_path):
    init_db(db_path)
    init_db(db_path)  # 重复建库不报错、不破坏数据


def test_insert_repo_dedupes_by_id_and_name(db_path):
    init_db(db_path)
    conn = connect(db_path)
    assert insert_repo(conn, 11, "o/demo", "d", "Rust", "main") == 1
    assert insert_repo(conn, 11, "o/renamed", "d", "Rust", "main") is None  # 同 github_id
    assert insert_repo(conn, 12, "O/Demo", "d", "Rust", "main") is None  # 同仓库名,不分大小写
    assert conn.execute("SELECT COUNT(*) FROM repos").fetchone()[0] == 1
    conn.close()


def test_one_report_per_repo(db_path):
    init_db(db_path)
    conn = connect(db_path)
    insert_repo(conn, 11, "o/demo", "d", "Rust", "main")
    insert_report(conn, 1, None, "a", "# md", "<p/>", "[]", "{}")
    with pytest.raises(sqlite3.IntegrityError):
        insert_report(conn, 1, None, "b", "# md2", "<p/>", "[]", "{}")
    conn.close()


def test_purge_repo_removes_everything_but_others(db_path):
    # 用户删除报告:仓库、任务、报告、章节、进度、两域检索全部清掉,其他仓库不受影响
    init_db(db_path)
    conn = connect(db_path)
    for rid, name in ((1, "o/gone"), (2, "o/stay")):
        insert_repo(conn, rid, name, "描述", "Go", "main")
        insert_task(conn, rid, 80, 1800)
        report_id = insert_report(conn, rid, None, "a", "# md", "<p/>", "[]", "{}")
        conn.execute("INSERT INTO report_sections(id, report_version_id, seq, title, path_chain, text_content) VALUES (?, ?, 0, 't', '0', 'x')", (rid * 100, report_id))
        conn.execute("INSERT INTO report_fts(rowid, title, text_content) VALUES (?, 't', 'x')", (rid * 100,))
        conn.execute("INSERT INTO reading_progress(report_version_id, top_percent, bottom_percent) VALUES (?, 5, 5)", (report_id,))
    conn.commit()

    assert purge_repo(conn, 1) == "o/gone"
    conn.commit()

    for table in ("tasks", "report_versions", "report_sections", "report_fts", "reading_progress", "repo_fts"):
        assert conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 1, table
    assert [r[0] for r in conn.execute("SELECT full_name FROM repos")] == ["o/stay"]
    assert purge_repo(conn, 999) is None  # 不存在:无副作用
    conn.close()


def test_legacy_database_keeps_data_and_accepts_writes(db_path):
    # 存量库(v1.0 结构,user_version=6):不迁移、不删数据;写入时给 kind / priority / version_no 旧列补默认值
    conn = sqlite3.connect(db_path)
    conn.executescript(_LEGACY_SCHEMA)
    conn.execute("INSERT INTO repos(id, github_id, full_name) VALUES (1, 11, 'o/old')")
    conn.execute("PRAGMA user_version=6")
    conn.commit()
    conn.close()

    init_db(db_path)

    conn = connect(db_path)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 6
    assert conn.execute("SELECT full_name FROM repos WHERE id=1").fetchone()[0] == "o/old"
    assert insert_repo(conn, 12, "o/new", None, None, "main") == 2
    task_id = insert_task(conn, 2, 80, 1800)
    row = conn.execute("SELECT kind, priority, status FROM tasks WHERE id=?", (task_id,)).fetchone()
    assert (row["kind"], row["priority"], row["status"]) == ("analyze", 0, "排队")
    report_id = insert_report(conn, 2, task_id, "a", "# md", "<p/>", "[]", "{}")
    assert conn.execute("SELECT version_no FROM report_versions WHERE id=?", (report_id,)).fetchone()[0] == 1
    conn.close()


def test_legacy_v5_database_upgrades(db_path):
    v5_schema = _LEGACY_SCHEMA.replace("archived INTEGER NOT NULL DEFAULT 0, ", "").replace(", archived INTEGER NOT NULL DEFAULT 0,", ",")
    conn = sqlite3.connect(db_path)
    conn.executescript(v5_schema)
    conn.execute("INSERT INTO repos(id, full_name) VALUES (1, 'o/old')")
    conn.execute("PRAGMA user_version=5")
    conn.commit()
    conn.close()

    init_db(db_path)

    conn = sqlite3.connect(db_path)
    assert conn.execute("PRAGMA user_version").fetchone()[0] == 6
    assert conn.execute("SELECT full_name FROM repos WHERE id=1").fetchone()[0] == "o/old"
    conn.close()
