# 检索:报告章节与仓库元信息两域索引和查询(FTS5 + jieba 预分词)
import re

import jieba
import nh3

_CJK = r"一-鿿"
# 片段来自分词文本,按 CJK 相邻去空格还原阅读形态;mark 标签位置不受影响
_STRIP = re.compile(rf"\s+(?=[{_CJK}])|(?<=[{_CJK}])\s+")
# FTS5 不索引纯标点 token(仓库名里的 / - . 最常见),查询里必须丢掉,否则 AND 永远不命中
_WORD = re.compile(rf"[0-9A-Za-z{_CJK}]")


def tokenize(text: str) -> str:
    # 索引与查询共用;空格连接供 FTS5 unicode61 消费
    return " ".join(w for w in (t.strip() for t in jieba.lcut(text)) if w)


def _match_expr(query: str) -> str:
    words = [w for w in tokenize(query).split() if _WORD.search(w)]
    # 前缀匹配:输入词前缀(如 ein / cloud / 一致)也能实时命中,避免必须敲全词才出结果
    return " AND ".join('"%s"*' % w.replace('"', '""') for w in words)


def index_section(conn, section_id: int, title: str, text_content: str) -> None:
    conn.execute(
        "INSERT OR REPLACE INTO report_fts(rowid, title, text_content) VALUES (?,?,?)",
        (section_id, tokenize(title), tokenize(text_content)),
    )


def index_repo(conn, repo_id: int) -> None:
    row = conn.execute("SELECT full_name, description FROM repos WHERE id=?", (repo_id,)).fetchone()
    if row is None:
        return
    conn.execute(
        "INSERT OR REPLACE INTO repo_fts(rowid, full_name, description) VALUES (?,?,?)",
        (repo_id, tokenize(row["full_name"]), tokenize(row["description"] or "")),
    )


def search(conn, query: str, limit: int = 20) -> list[dict]:
    match = _match_expr(query)
    if not match:
        return []
    report_sql = """
        SELECT 'report' AS kind, r.id AS repo_id, r.full_name,
               rv.id AS version_id, s.seq, s.title,
               snippet(report_fts, 1, '<mark>', '</mark>', '…', 16) AS snippet
        FROM report_fts
        JOIN report_sections s ON s.id = report_fts.rowid
        JOIN report_versions rv ON rv.id = s.report_version_id
        JOIN repos r ON r.id = rv.repo_id
        WHERE report_fts MATCH ? LIMIT ?"""
    repo_sql = """
        SELECT 'repo' AS kind, r.id AS repo_id, r.full_name,
               rv.id AS version_id, NULL AS seq, NULL AS title,
               snippet(repo_fts, 1, '<mark>', '</mark>', '…', 16) AS snippet
        FROM repo_fts
        JOIN repos r ON r.id = repo_fts.rowid
        LEFT JOIN (SELECT repo_id, MAX(id) AS id FROM report_versions GROUP BY repo_id) rv ON rv.repo_id = r.id
        WHERE repo_fts MATCH ? LIMIT ?"""
    hits: list[dict] = []
    for sql in (report_sql, repo_sql):
        for row in conn.execute(sql, (match, limit)):
            hit = dict(row)
            # 服务端转义正文后仅保留 <mark> 白名单,防报告内容注入
            hit["snippet"] = nh3.clean(_STRIP.sub("", hit["snippet"]), tags={"mark"})
            hits.append(hit)
    return hits
