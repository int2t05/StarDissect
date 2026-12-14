# 分析 agent 测试:仓库快照与工具集(HTTP 走 httpx.MockTransport)、落库(真实 DB)
# LLM 端到端为真实调用:仅当显式设 STARDISSECT_IT_LLM=1 且有密钥时运行,否则跳过
import json
import os

import httpx
import pytest

from app import net
from app.agents import prompts, runner, tools
from app.agents.runner import ReportDraft, Section
from app.db import connect, init_db
from app.search import indexer
from app.tasks.queue import TaskLimited


@pytest.fixture()
def db(tmp_path):
    p = tmp_path / "app.db"
    init_db(p)
    return connect(p)


@pytest.fixture()
def snapshot():
    return tools.RepoSnapshot(
        full_name="o/r", description="示例", topics=["cli"], license="MIT", stars=1234,
        created_at="2024-01-01", pushed_at="2026-12-10", default_branch="main", head_sha="a" * 40,
        languages={"Rust": 900, "Shell": 100}, readme="# demo\n\n一个示例仓库",
        tree=["src/", "src/core/", "docs/", "docs/usage.md", "README.md", "Cargo.toml"],
    )


@pytest.fixture()
def deps(snapshot):
    return tools.AgentDeps(snapshot=snapshot, github_token="t")


class _Ctx:
    def __init__(self, deps):
        self.deps = deps


def _mock_client(handler):
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


_META = {
    "full_name": "o/r", "description": "示例", "homepage": "https://example.com", "topics": ["cli"],
    "license": {"spdx_id": "MIT"}, "stargazers_count": 1234, "created_at": "2024-01-01T00:00:00Z",
    "pushed_at": "2026-12-10T00:00:00Z", "default_branch": "main",
}
_TREE = {
    "truncated": False,
    "tree": [
        {"path": "src", "type": "tree"}, {"path": "src/main.rs", "type": "blob"},
        {"path": "src/core", "type": "tree"}, {"path": "src/core/lib.rs", "type": "blob"},
        {"path": "docs", "type": "tree"}, {"path": "docs/usage.md", "type": "blob"},
        {"path": "docs/deep/a/b/c.md", "type": "blob"}, {"path": "docs/a/b/c/d/e/f.md", "type": "blob"},
        {"path": "README.md", "type": "blob"}, {"path": "Cargo.toml", "type": "blob"},
        {"path": "node_modules", "type": "tree"}, {"path": "node_modules/x/README.md", "type": "blob"},
    ],
}


def _snapshot_handler(calls):
    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        path = request.url.path
        if path == "/repos/o/r":
            return httpx.Response(200, json=_META)
        if path == "/repos/o/r/commits":
            return httpx.Response(200, json=[{"sha": "b" * 40}])
        if path == "/repos/o/r/readme":
            return httpx.Response(200, text="# demo\n\n一个示例仓库")
        if path == "/repos/o/r/languages":
            return httpx.Response(200, json={"Rust": 900, "Shell": 100})
        if path == f"/repos/o/r/git/trees/{'b' * 40}":
            return httpx.Response(200, json=_TREE)
        return httpx.Response(404)

    return handler


# ---------- 仓库快照与工具 ----------

async def test_fetch_snapshot_builds_docs_only_snapshot(monkeypatch):
    calls = []
    monkeypatch.setattr(tools, "_github_client", lambda token: _mock_client(_snapshot_handler(calls)))
    s = await tools.fetch_snapshot("o/r", "t")
    assert s.head_sha == "b" * 40 and s.default_branch == "main"
    assert s.readme.startswith("# demo") and s.languages == {"Rust": 900, "Shell": 100}
    assert s.license == "MIT" and s.stars == 1234 and s.topics == ["cli"]
    # 目录摘要只留浅层目录与可读文档/清单(文档最多 5 层):源码、依赖目录、过深的文档都不进
    assert {"src/", "src/core/", "docs/", "docs/usage.md", "docs/deep/a/b/c.md", "README.md", "Cargo.toml"} <= set(s.tree)
    assert "src/main.rs" not in s.tree and "src/core/lib.rs" not in s.tree
    assert not any("node_modules" in p for p in s.tree)
    assert "docs/a/b/c/d/e/f.md" not in s.tree
    assert s.tree_truncated is False


async def test_fetch_snapshot_missing_repo_fails_without_retry(monkeypatch):
    calls = []

    def handler(request):
        calls.append(request.url.path)
        return httpx.Response(404)

    monkeypatch.setattr(net, "BACKOFF_SEC", 0)
    monkeypatch.setattr(tools, "_github_client", lambda token: _mock_client(handler))
    with pytest.raises(RuntimeError, match="仓库快照获取失败"):
        await tools.fetch_snapshot("o/none", "t")
    assert calls == ["/repos/o/none"]  # 404 不重试


async def test_fetch_snapshot_retries_transport_error(monkeypatch):
    calls = []
    flaky = {"left": 1}

    def handler(request):
        if flaky["left"]:
            flaky["left"] -= 1
            raise httpx.ConnectError("抖动", request=request)
        return _snapshot_handler(calls)(request)

    monkeypatch.setattr(net, "BACKOFF_SEC", 0)
    monkeypatch.setattr(tools, "_github_client", lambda token: _mock_client(handler))
    s = await tools.fetch_snapshot("o/r", "t")
    assert s.full_name == "o/r"
    assert len(calls) == 5  # 第一个请求抖动一次后重试成功,其余四个请求一次通过


async def test_fetch_snapshot_gives_up_after_retries(monkeypatch):
    # 传输层一直失败:重试用尽后上抛,消息以「仓库快照获取失败」开头,队列据此自动重排
    calls = []

    def handler(request):
        calls.append(request.url.path)
        raise httpx.ConnectError("连不上", request=request)

    monkeypatch.setattr(net, "BACKOFF_SEC", 0)
    monkeypatch.setattr(tools, "_github_client", lambda token: _mock_client(handler))
    with pytest.raises(RuntimeError, match="仓库快照获取失败"):
        await tools.fetch_snapshot("o/r", "t")
    assert len(calls) == net.ATTEMPTS


async def test_read_doc_allows_docs_and_rejects_source(deps, monkeypatch):
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.url.path, request.url.params.get("ref"), request.headers.get("accept")))
        if request.url.path == "/repos/o/r/contents/README.md":
            return httpx.Response(200, text="文档正文")
        return httpx.Response(404)

    monkeypatch.setattr(tools, "_github_client", lambda token: _mock_client(handler))
    assert await tools.read_doc(_Ctx(deps), "README.md") == "文档正文"
    assert seen == [("/repos/o/r/contents/README.md", "a" * 40, "application/vnd.github.raw")]  # 锚定快照版本
    assert (await tools.read_doc(_Ctx(deps), "src/main.rs")).startswith("不是可读文档")
    assert await tools.read_doc(_Ctx(deps), "../secret.md") == "路径不合法: ../secret.md"
    assert await tools.read_doc(_Ctx(deps), "nope.md") == "文件不存在: nope.md"
    assert await tools.read_doc(_Ctx(deps), "node_modules/x/README.md") == "路径不合法: node_modules/x/README.md"


@pytest.mark.parametrize("path, ok", [
    ("README.md", True), ("docs/guide/intro.rst", True), ("Cargo.toml", True), ("package.json", True),
    (".github/workflows/ci.yml", True), ("src/main.rs", False), ("app/server.py", False),
    ("Makefile", True), ("scripts/setup.sh", False), ("notes.txt", True),
])
def test_is_doc_whitelist(path, ok):
    assert tools.is_doc(path) is ok


async def test_list_tree_respects_path_and_depth(deps):
    root = await tools.list_tree(_Ctx(deps))
    assert "d src" in root and "d docs" in root and "f README.md" in root and "f Cargo.toml" in root
    assert "f src/core/" not in root  # depth=2:二级目录内的条目不展开
    docs = await tools.list_tree(_Ctx(deps), "docs")
    assert docs == "f docs/usage.md"
    assert (await tools.list_tree(_Ctx(deps), "src/core", 1)).startswith("(")


async def test_repo_overview_summarises_snapshot(deps):
    text = await tools.repo_overview(_Ctx(deps))
    assert "仓库: o/r" in text and "Rust 90.0%" in text and "Shell 10.0%" in text
    assert "README.md" in text and "Cargo.toml" in text and "a" * 7 in text
    assert "一个示例仓库" in text


async def test_web_fetch_returns_readable_text(deps, monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/ok":
            return httpx.Response(200, text=(
                "<html><head><title>向量数据库</title><script>var x = 1;</script></head>"
                "<body><h1>标题</h1><p>第一段</p><p>第二段</p></body></html>"
            ))
        return httpx.Response(404)

    monkeypatch.setattr(tools, "_web_client", lambda: _mock_client(handler))
    out = await tools.web_fetch(_Ctx(deps), "https://example.com/ok")
    assert "标题: 向量数据库" in out and "第一段" in out and "第二段" in out
    assert "var x" not in out and "<p>" not in out
    assert (await tools.web_fetch(_Ctx(deps), "ftp://example.com")).startswith("不是 http(s) 链接")
    assert (await tools.web_fetch(_Ctx(deps), "https://example.com/missing")).startswith("获取失败")


# ---------- 落库 ----------

def _draft():
    return ReportDraft(
        tagline="一句话定位",
        sections=[
            Section(title="项目定位", body="这是 **定位**。\n\n> [author] 见官方说明 (https://example.com/post, 2026-10-01)"),
            Section(title="01 编程语言与代码品味", body="### 所有权\n\n编译器管内存。"),
            Section(title="可迁移经验", body="结论:函数即接口。"),
        ],
    )


def test_persist_report_writes_report_sections_and_index(db):
    db.execute("INSERT INTO repos(id, full_name) VALUES (1, 'o/r')")
    db.commit()
    report_id = runner.persist_report(db, 1, task_id=None, commit_anchor="a" * 40, draft=_draft())

    row = db.execute("SELECT repo_id, markdown, meta_json FROM report_versions WHERE id=?", (report_id,)).fetchone()
    assert row["repo_id"] == 1 and row["markdown"].startswith("## 项目定位")
    meta = json.loads(row["meta_json"])
    assert meta["tagline"] == "一句话定位" and meta["commit_anchor"] == "a" * 40
    # 结构校验:定位 + 01 板块命中;「可迁移经验」是旧报告的章节名,记为自造
    assert meta["structure_check"]["covered_sections"] == ["01 编程语言与代码品味"]
    assert meta["structure_check"]["unknown_sections"] == ["可迁移经验"]
    # 章节与检索:报告域可按章节命中
    assert db.execute("SELECT COUNT(*) FROM report_sections WHERE report_version_id=?", (report_id,)).fetchone()[0] == 4
    hits = [h for h in indexer.search(db, "定位") if h["kind"] == "report"]
    assert hits and hits[0]["version_id"] == report_id and hits[0]["seq"] == 0


def test_canonical_title_strips_list_numbers_and_suffixes():
    # 实测:模型把提示词里的列表序号写进了标题(「2. 01 编程语言与代码品味」),或给标题加后缀
    assert runner.canonical_title("1. 项目定位") == "项目定位"
    assert runner.canonical_title("2. 01 编程语言与代码品味") == "01 编程语言与代码品味"
    assert runner.canonical_title("3、03 AI 与大模型工程") == "03 AI 与大模型工程"
    assert runner.canonical_title("（4）04 产品思维与 UI/UX 设计") == "04 产品思维与 UI/UX 设计"
    assert runner.canonical_title("项目定位:它是什么") == "项目定位"
    assert runner.canonical_title("可迁移经验") == "可迁移经验"  # 自造章节原样保留,交给结构校验记录


def test_persist_report_normalizes_titles(db):
    db.execute("INSERT INTO repos(id, full_name) VALUES (1, 'o/r')")
    db.commit()
    report_id = runner.persist_report(db, 1, None, "a" * 40, ReportDraft(
        tagline="t",
        sections=[Section(title="1. 项目定位", body="定位。"), Section(title="2. 02 系统架构与计算机底层", body="架构。")],
    ))
    titles = [r["title"] for r in db.execute("SELECT title FROM report_sections WHERE report_version_id=? ORDER BY seq", (report_id,))]
    assert titles == ["项目定位", "02 系统架构与计算机底层"]
    meta = json.loads(db.execute("SELECT meta_json FROM report_versions WHERE id=?", (report_id,)).fetchone()["meta_json"])
    assert meta["structure_check"]["covered_sections"] == ["02 系统架构与计算机底层"]
    assert meta["structure_check"]["issues"] == []


def test_structure_check_flags_overlong_body():
    result = _check(["项目定位", "01 编程语言与代码品味"], plain="字" * (runner.MAX_CHARS + 1))
    assert result["chars"] == runner.MAX_CHARS + 1
    assert any("超过" in issue for issue in result["issues"])
    assert _check(["项目定位", "01 编程语言与代码品味"], plain="字" * runner.MAX_CHARS)["issues"] == []


def test_persist_report_drops_when_repo_removed(db):
    # 分析期间用户删除了报告:不落库,任务按流程性终止归档
    db.execute("INSERT INTO repos(id, full_name) VALUES (1, 'o/r')")
    db.commit()
    db.execute("DELETE FROM repos WHERE id=1")
    db.commit()
    with pytest.raises(TaskLimited, match="仓库已被移出"):
        runner.persist_report(db, 1, task_id=None, commit_anchor="a" * 40, draft=_draft())
    assert db.execute("SELECT COUNT(*) FROM report_versions").fetchone()[0] == 0


# ---------- 结构校验 ----------

def _check(titles, md="", plain=""):
    return runner._structure_check(md, [{"title": t, "level": 2} for t in titles], plain)


def test_structure_check_accepts_lead_plus_any_subset():
    result = _check(["项目定位", "02 系统架构与计算机底层", "05 开发工具与工程环境"])
    assert result["covered_sections"] == ["02 系统架构与计算机底层", "05 开发工具与工程环境"]
    assert result["unknown_sections"] == [] and result["issues"] == []
    assert result["heading_counts"] == {"h2": 3, "h3": 0} and result["mermaid_blocks"] == 0


def test_structure_check_flags_missing_lead_unknown_and_order():
    result = _check(["02 系统架构与计算机底层", "自造章节", "01 编程语言与代码品味"])
    assert "缺主章节: 项目定位" in result["issues"]
    assert "五板块顺序错误" in result["issues"]
    assert "自造主章节: 自造章节" in result["issues"]
    assert _check(["项目定位"])["issues"] == ["五板块均未覆盖"]


def test_structure_check_counts_only_h2_and_limits_mermaid():
    sections = [{"title": "项目定位", "level": 2}, {"title": "01 编程语言与代码品味", "level": 3}]
    result = runner._structure_check("## 项目定位\n\n### 01 编程语言与代码品味", sections)
    assert result["covered_sections"] == [] and result["heading_counts"] == {"h2": 1, "h3": 1}
    many = "```mermaid\n```\n" * 3
    assert "Mermaid 超过 2 张" in _check(["项目定位", "01 编程语言与代码品味"], many)["issues"]


# ---------- 提示词契约 ----------

def test_prompt_declares_five_sections_and_forbids_source():
    text = prompts.ANALYZER_INSTRUCTIONS
    for title in runner.FIVE_SECTIONS:
        assert title in text  # 章节名与结构校验逐字一致
    assert runner.LEAD_SECTION in text
    assert "不读源码" in text and "不出现源码文件、目录、行号" in text
    assert "不写证据块" in text and "标识符[\"标签\"]" in text  # 不出依据块;Mermaid 节点写法给正例
    assert "1200 字以内" in text and "最多 2 张" in text
    assert "常见替代" in text  # 特色相对竞品
    assert "web_fetch" in text and "内联软链接" in text  # 术语链接须核实
    assert "emoji" in text
    assert not hasattr(prompts, "CLASSIFIER_INSTRUCTIONS")  # 不再有分类提示词


@pytest.mark.skipif(
    not (os.environ.get("STARDISSECT_IT_LLM") == "1" and (os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("OPENAI_API_KEY"))),
    reason="LLM 端到端为真实调用:需 STARDISSECT_IT_LLM=1 与密钥",
)
async def test_run_task_end_to_end_with_real_llm(tmp_path):
    # 真实 LLM 全链路:快照→导读→落库→检索;需显式开启
    db_path = tmp_path / "app.db"
    init_db(db_path)
    conn = connect(db_path)
    conn.execute("INSERT INTO repos(id, github_id, full_name) VALUES (1, 1, 'pallets/click')")
    conn.execute(
        "INSERT INTO settings(key, value) VALUES ('ai_model', ?)",
        (os.environ.get("STARDISSECT_IT_MODEL", "anthropic:claude-haiku-4-5-20251001"),),
    )
    conn.execute("INSERT INTO tasks(repo_id, status, turn_limit, time_limit_sec) VALUES (1, '排队', 30, 900)")
    conn.commit()
    task = conn.execute("SELECT * FROM tasks").fetchone()
    repo = conn.execute("SELECT * FROM repos").fetchone()
    status, report_id = await runner.run_task(conn, task, repo)
    assert status == "ok" and report_id == 1
    assert conn.execute("SELECT COUNT(*) FROM report_sections").fetchone()[0] > 0
