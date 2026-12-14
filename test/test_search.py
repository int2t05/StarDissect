# 检索测试:jieba 分词、两域索引(报告章节 / 仓库)、snippet 命中
from app.db import connect, init_db, insert_repo
from app.search import indexer


def _seed(db_path):
    init_db(db_path)
    conn = connect(db_path)
    insert_repo(conn, 11, "miniflux/miniflux", "极简 订阅 阅读器 扩展 机制 示例", "Go", "main")
    conn.execute(
        "INSERT INTO report_versions(id, repo_id, commit_anchor, html, sections_json)"
        " VALUES (10, 1, 'abc', '<p>x</p>', '[]')"
    )
    conn.execute(
        "INSERT INTO report_sections(id, report_version_id, seq, title, path_chain, text_content)"
        " VALUES (100, 10, 0, '系统 设计', '0', '')"
    )
    indexer.index_section(conn, 100, "系统 设计", "扩展 机制 基于 中间件 层")
    indexer.index_repo(conn, 1)
    conn.commit()
    return conn


def test_tokenize_segments_and_joins():
    out = indexer.tokenize("模块边界清晰且可扩展")
    assert out == "模块 边界 清晰 且 可 扩展" or out.count(" ") >= 2  # 分词非空且空格连接
    assert indexer.tokenize("") == ""


def test_search_hits_both_domains(tmp_path):
    conn = _seed(tmp_path / "app.db")
    assert {r["kind"] for r in indexer.search(conn, "扩展机制")} == {"report", "repo"}
    conn.close()


def test_report_hit_carries_grouping_fields(tmp_path):
    conn = _seed(tmp_path / "app.db")
    r = [x for x in indexer.search(conn, "扩展机制") if x["kind"] == "report"][0]
    assert (r["repo_id"], r["version_id"], r["seq"], r["title"]) == (1, 10, 0, "系统 设计")
    assert "<mark>" in r["snippet"] and "扩展" in r["snippet"]
    conn.close()


def test_snippet_humanized_strips_cjk_spaces(tmp_path):
    conn = _seed(tmp_path / "app.db")
    r = [x for x in indexer.search(conn, "扩展机制") if x["kind"] == "report"][0]
    # 检索列存的是分词文本,片段按 CJK 相邻去空格还原阅读形态;mark 保持
    assert "基 于" not in r["snippet"] and "<mark>" in r["snippet"]
    conn.close()


def test_search_handles_punctuation_in_repo_names(tmp_path):
    # 仓库名里的 / - . 不是 FTS5 的词:查询必须丢掉这些标点 token,否则 AND 永远不命中
    conn = _seed(tmp_path / "app.db")
    assert [h["kind"] for h in indexer.search(conn, "miniflux/miniflux")] == ["repo"]
    assert indexer.search(conn, "---") == []
    conn.close()


def test_search_no_result_is_empty(tmp_path):
    conn = _seed(tmp_path / "app.db")
    assert indexer.search(conn, "不存在的词组xyzq") == []
    assert indexer.search(conn, "   ") == []
    conn.close()
