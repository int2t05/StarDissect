# SQLite 数据层:WAL 连接、schema、删除路径
# 只管四件事:仓库列表(repos)、报告(report_versions,每仓库一份)、任务队列(tasks),外加检索与阅读进度
# 存量库(v1.0 结构)里多出来的表与列一律不动;写入时由 insert_task / insert_report 给旧列补默认值
import sqlite3
from pathlib import Path

from app.search import indexer

SCHEMA = """
CREATE TABLE IF NOT EXISTS repos (
    id INTEGER PRIMARY KEY,
    github_id INTEGER UNIQUE,
    full_name TEXT NOT NULL UNIQUE,
    description TEXT,
    language TEXT,
    default_branch TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS tasks (
    id INTEGER PRIMARY KEY,
    repo_id INTEGER NOT NULL REFERENCES repos(id),
    status TEXT NOT NULL CHECK (status IN ('排队','进行','完成','失败','中断')),
    turn_limit INTEGER NOT NULL,
    time_limit_sec INTEGER NOT NULL,
    auto_retries INTEGER NOT NULL DEFAULT 0,
    started_at TEXT,
    finished_at TEXT,
    fail_reason TEXT
);

CREATE TABLE IF NOT EXISTS report_versions (
    id INTEGER PRIMARY KEY,
    repo_id INTEGER NOT NULL UNIQUE REFERENCES repos(id),
    task_id INTEGER REFERENCES tasks(id),
    commit_anchor TEXT NOT NULL,
    markdown TEXT NOT NULL DEFAULT '',
    html TEXT NOT NULL,
    sections_json TEXT NOT NULL,
    meta_json TEXT NOT NULL DEFAULT '{}',
    read INTEGER NOT NULL DEFAULT 0,
    favorited INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS report_sections (
    id INTEGER PRIMARY KEY,
    report_version_id INTEGER NOT NULL REFERENCES report_versions(id),
    seq INTEGER NOT NULL,
    title TEXT NOT NULL,
    path_chain TEXT NOT NULL,
    text_content TEXT NOT NULL DEFAULT ''
);

-- FTS5 自持文本表:索引存分词副本,snippet() 从副本取(中文预分词)
CREATE VIRTUAL TABLE IF NOT EXISTS report_fts USING fts5(
    title, text_content
);

CREATE VIRTUAL TABLE IF NOT EXISTS repo_fts USING fts5(
    full_name, description
);

CREATE TABLE IF NOT EXISTS reading_progress (
    report_version_id INTEGER PRIMARY KEY REFERENCES report_versions(id),
    anchor TEXT,
    top_percent REAL NOT NULL DEFAULT 0,
    bottom_percent REAL NOT NULL DEFAULT 0,
    highest_anchor TEXT,
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""

SCHEMA_VERSION = 6

# 存量库(v1.0 及更早)升级到 v6 的增量;新库直接建全量,不走这里
LEGACY_MIGRATIONS = {
    3: ["ALTER TABLE tasks ADD COLUMN auto_retries INTEGER NOT NULL DEFAULT 0"],
    5: [
        "ALTER TABLE repos ADD COLUMN archived INTEGER NOT NULL DEFAULT 0",
        "ALTER TABLE repos ADD COLUMN behind_count INTEGER",
        "ALTER TABLE repos ADD COLUMN behind_checked_at TEXT",
        "ALTER TABLE repos ADD COLUMN behind_anchor TEXT",
        "ALTER TABLE report_versions ADD COLUMN archived INTEGER NOT NULL DEFAULT 0",
    ],
}


def connect(db_path: Path) -> sqlite3.Connection:
    # WAL + 外键强制 + 忙等待;多连接(每请求/每任务各一)靠 WAL 串行写
    conn = sqlite3.connect(db_path, timeout=10)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=5000")
    conn.row_factory = sqlite3.Row
    return conn


def columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {r["name"] for r in conn.execute(f"PRAGMA table_info({table})")}


def insert_repo(conn: sqlite3.Connection, github_id: int, full_name: str, description: str | None,
                language: str | None, default_branch: str) -> int | None:
    """仓库入列并进检索索引;已存在(按 github_id 或仓库名,不分大小写)则不重复。
    返回新 id,已存在返回 None。"""
    exists = conn.execute(
        "SELECT 1 FROM repos WHERE github_id=? OR full_name=? COLLATE NOCASE", (github_id, full_name)
    ).fetchone()
    if exists:
        return None
    repo_id = conn.execute(
        "INSERT INTO repos(github_id, full_name, description, language, default_branch) VALUES (?,?,?,?,?)",
        (github_id, full_name, description, language, default_branch or "main"),
    ).lastrowid
    indexer.index_repo(conn, repo_id)
    return repo_id


def insert_task(conn: sqlite3.Connection, repo_id: int, turn_limit: int, time_limit_sec: int, auto_retries: int = 0) -> int:
    """排队一个分析任务;存量库的 kind / priority 旧列补默认值。"""
    fields = {"repo_id": repo_id, "status": "排队", "turn_limit": turn_limit,
              "time_limit_sec": time_limit_sec, "auto_retries": auto_retries}
    cols = columns(conn, "tasks")
    if "kind" in cols:
        fields["kind"] = "analyze"
    if "priority" in cols:
        fields["priority"] = 0
    names = ", ".join(fields)
    marks = ", ".join("?" * len(fields))
    return conn.execute(f"INSERT INTO tasks({names}) VALUES ({marks})", list(fields.values())).lastrowid


def insert_report(conn: sqlite3.Connection, repo_id: int, task_id: int | None, commit_anchor: str,
                  markdown: str, html: str, sections_json: str, meta_json: str) -> int:
    """落一份报告(每仓库一份);存量库的 version_no 旧列固定写 1,不再有版本号。"""
    fields = {"repo_id": repo_id, "task_id": task_id, "commit_anchor": commit_anchor, "markdown": markdown,
              "html": html, "sections_json": sections_json, "meta_json": meta_json}
    if "version_no" in columns(conn, "report_versions"):
        fields["version_no"] = 1
    names = ", ".join(fields)
    marks = ", ".join("?" * len(fields))
    return conn.execute(f"INSERT INTO report_versions({names}) VALUES ({marks})", list(fields.values())).lastrowid


def _purge_report_rows(conn: sqlite3.Connection, report_id: int) -> None:
    for sid in conn.execute("SELECT id FROM report_sections WHERE report_version_id=?", (report_id,)):
        conn.execute("DELETE FROM report_fts WHERE rowid=?", (sid["id"],))
    conn.execute("DELETE FROM report_sections WHERE report_version_id=?", (report_id,))
    conn.execute("DELETE FROM reading_progress WHERE report_version_id=?", (report_id,))
    conn.execute("DELETE FROM report_versions WHERE id=?", (report_id,))


def purge_repo(conn: sqlite3.Connection, repo_id: int) -> str | None:
    """把仓库连同报告、任务、检索行一起删掉(用户手动删除报告时走这里)。不提交,事务归调用方。
    返回被删仓库的 full_name;仓库不存在返回 None。"""
    row = conn.execute("SELECT full_name FROM repos WHERE id=?", (repo_id,)).fetchone()
    if row is None:
        return None
    for report in conn.execute("SELECT id FROM report_versions WHERE repo_id=?", (repo_id,)):
        _purge_report_rows(conn, report["id"])
    conn.execute("DELETE FROM tasks WHERE repo_id=?", (repo_id,))
    conn.execute("DELETE FROM repo_fts WHERE rowid=?", (repo_id,))
    conn.execute("DELETE FROM repos WHERE id=?", (repo_id,))
    return row["full_name"]


def init_db(db_path: Path) -> None:
    """建库或升级:新库直接建全量;存量库按版本补增量。两者最终都落在 SCHEMA_VERSION。"""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = connect(db_path)
    try:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        conn.executescript(SCHEMA)  # 全 IF NOT EXISTS:新库建全量,存量库幂等补齐缺的表
        if version < SCHEMA_VERSION:
            for v in range(version, SCHEMA_VERSION):
                for stmt in LEGACY_MIGRATIONS.get(v + 1, []):
                    try:
                        conn.execute(stmt)
                    except sqlite3.OperationalError:
                        pass  # 列已存在
            conn.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
        conn.commit()
    finally:
        conn.close()
