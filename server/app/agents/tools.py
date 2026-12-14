# Agent 工具集:仓库元信息与文档(经 GitHub API;只读文档与工程清单,不读源码)+ 只读外部检索
# 「线索≠证据」纪律的契约见 docs/v1.0/tech.md §4,此处仅简述
import asyncio
import html
import logging
import re
from dataclasses import dataclass, field
from urllib.parse import quote

import httpx
from pydantic_ai import RunContext

from app import config
from app.agents import websearch

logger = logging.getLogger("stardissect.tools")

# 可读范围:文档后缀 + 常见工程清单文件名 + CI 工作流。源码后缀一律不在其中
DOC_SUFFIXES = {".md", ".mdx", ".rst", ".txt", ".adoc"}
MANIFEST_NAMES = {
    "package.json", "Cargo.toml", "pyproject.toml", "setup.py", "setup.cfg", "requirements.txt",
    "go.mod", "pom.xml", "build.gradle", "build.gradle.kts", "Gemfile", "composer.json",
    "CMakeLists.txt", "Makefile", "Dockerfile", "Containerfile", "justfile", "Taskfile.yml",
    "pnpm-workspace.yaml", "tsconfig.json", "deno.json", "mix.exs", "pubspec.yaml", "Package.swift",
}
# 依赖与产物目录:目录树摘要里跳过,read_doc 也不读
VENDOR_DIRS = {"node_modules", "vendor", "dist", "build", "target", ".git", "site-packages", "__pycache__"}
_SCRIPT_STYLE = re.compile(r"<(script|style|noscript|svg)\b.*?</\1>", re.S | re.I)
_BLOCK_END = re.compile(r"<(br|/p|/div|/li|/h[1-6]|/tr|/blockquote)\b[^>]*>", re.I)
_TAGS = re.compile(r"<[^>]+>")
_SPACES = re.compile(r"[ \t\r\f\v]+")
_TITLE = re.compile(r"<title[^>]*>(.*?)</title>", re.S | re.I)


@dataclass
class RepoSnapshot:
    """分析所依据的仓库快照:元信息 + README + 目录结构摘要 + 文档清单。不含任何源码内容。"""
    full_name: str
    description: str = ""
    homepage: str = ""
    topics: list[str] = field(default_factory=list)
    license: str = ""
    stars: int = 0
    created_at: str = ""
    pushed_at: str = ""
    default_branch: str = "main"
    head_sha: str = ""
    languages: dict[str, int] = field(default_factory=dict)
    readme: str = ""
    tree: list[str] = field(default_factory=list)   # 目录以 / 结尾;其余为可读文档/清单
    tree_truncated: bool = False                    # GitHub 目录树被截断(超大仓库)


@dataclass
class AgentDeps:
    snapshot: RepoSnapshot
    github_token: str | None = None
    search_chain: "websearch.SearchChain | None" = None  # 网络搜索降级链(参考 Cognik 模式)


def is_doc(path: str) -> bool:
    """路径是否属于可读范围(文档、工程清单、CI 工作流)。"""
    name = path.rsplit("/", 1)[-1]
    if name in MANIFEST_NAMES:
        return True
    if path.startswith(".github/workflows/") and name.endswith((".yml", ".yaml")):
        return True
    return "." in name and name[name.rindex("."):].lower() in DOC_SUFFIXES


def _vendored(path: str) -> bool:
    return any(part in VENDOR_DIRS for part in path.split("/"))


def _github_client(token: str | None) -> httpx.AsyncClient:
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "StarDissect/1.0"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return httpx.AsyncClient(headers=headers, timeout=30, follow_redirects=True)


def _web_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=30, follow_redirects=True, headers={"User-Agent": "StarDissect/1.0"})


def html_to_text(raw: str) -> str:
    """网页 HTML → 可读文本:去掉脚本/样式/标签,块级元素结尾换行,压缩空白。"""
    text = _SCRIPT_STYLE.sub(" ", raw)
    text = _BLOCK_END.sub("\n", text)
    text = html.unescape(_TAGS.sub(" ", text))
    lines = (_SPACES.sub(" ", line).strip() for line in text.splitlines())
    return "\n".join(line for line in lines if line)


def _language_share(languages: dict[str, int]) -> str:
    total = sum(languages.values())
    if not total:
        return "(未知)"
    top = sorted(languages.items(), key=lambda kv: -kv[1])[:6]
    return "、".join(f"{name} {share * 100:.1f}%" for name, share in ((n, b / total) for n, b in top))


def _summarize_tree(entries: list[dict]) -> tuple[list[str], bool]:
    """目录树 → 摘要:浅层目录全留,可读文档按层级由浅到深补足,总条数封顶。"""
    dirs, docs = [], []
    for e in entries:
        path = e.get("path", "")
        if not path or _vendored(path):
            continue
        depth = path.count("/")
        if e.get("type") == "tree":
            if depth < 3:
                dirs.append(path + "/")
        elif depth <= 5 and is_doc(path):
            docs.append((depth, path))
    kept = sorted(dirs) + [p for _, p in sorted(docs)[: max(0, config.MAX_TREE_ENTRIES - len(dirs))]]
    return kept[: config.MAX_TREE_ENTRIES], len(dirs) + len(docs) > len(kept)


async def fetch_snapshot(full_name: str, token: str | None) -> RepoSnapshot:
    """经 GitHub API 拉取分析所需的仓库快照(不克隆)。网络抖动退避重试;
    仓库不存在/无权限/被限流直接失败,其余错误重试耗尽后上抛,消息以「仓库快照获取失败」开头供队列识别重排。"""
    base = f"https://api.github.com/repos/{full_name}"
    last: Exception | None = None
    for attempt in range(1, config.SNAPSHOT_ATTEMPTS + 1):
        try:
            async with _github_client(token) as client:
                meta = await client.get(base)
                meta.raise_for_status()
                meta = meta.json()
                branch = meta.get("default_branch") or "main"
                head = await client.get(f"{base}/commits", params={"sha": branch, "per_page": 1})
                head.raise_for_status()
                head_sha = head.json()[0]["sha"]
                readme, languages, tree = await asyncio.gather(
                    client.get(f"{base}/readme", headers={"Accept": "application/vnd.github.raw"}),
                    client.get(f"{base}/languages"),
                    client.get(f"{base}/git/trees/{head_sha}", params={"recursive": "1"}),
                )
                for r in (readme, languages, tree):
                    r.raise_for_status()
            kept, truncated = _summarize_tree(tree.json().get("tree", []))
            return RepoSnapshot(
                full_name=meta.get("full_name") or full_name,
                description=meta.get("description") or "",
                homepage=meta.get("homepage") or "",
                topics=meta.get("topics") or [],
                license=(meta.get("license") or {}).get("spdx_id") or "",
                stars=int(meta.get("stargazers_count") or 0),
                created_at=(meta.get("created_at") or "")[:10],
                pushed_at=(meta.get("pushed_at") or "")[:10],
                default_branch=branch,
                head_sha=head_sha,
                languages=languages.json(),
                readme=readme.text[:6000],
                tree=kept,
                tree_truncated=truncated or bool(tree.json().get("truncated")),
            )
        except httpx.HTTPStatusError as e:
            if e.response.status_code in (403, 404, 422):
                raise RuntimeError(f"仓库快照获取失败:GitHub 返回 {e.response.status_code}(仓库不存在、无权限或被限流)") from e
            last = e
        except (httpx.HTTPError, KeyError, IndexError, ValueError) as e:
            last = e
        if attempt < config.SNAPSHOT_ATTEMPTS:
            logger.warning("仓库快照拉取失败(第 %s 次,%ss 后重试):%s", attempt, config.SNAPSHOT_BACKOFF_SEC, last)
            await asyncio.sleep(config.SNAPSHOT_BACKOFF_SEC)
    raise RuntimeError(f"仓库快照获取失败:{type(last).__name__}: {last}") from last


def overview_text(s: RepoSnapshot) -> str:
    """快照 → 给模型看的仓库概览(元信息 + 语言占比 + 顶层结构 + 可读文档清单 + README 开头)。"""
    top_level = [p for p in s.tree if "/" not in p.rstrip("/")]
    docs = [p for p in s.tree if not p.endswith("/")]
    lines = [
        f"仓库: {s.full_name}",
        f"描述: {s.description or '(无)'}",
        f"主页: {s.homepage or '(无)'}",
        f"主题标签: {', '.join(s.topics) or '(无)'}",
        f"许可证: {s.license or '(未知)'}",
        f"星标: {s.stars:,} · 创建 {s.created_at or '?'} · 最近提交 {s.pushed_at or '?'}",
        f"默认分支: {s.default_branch} @ {s.head_sha[:7]}",
        f"语言占比: {_language_share(s.languages)}",
        f"顶层结构: {', '.join(top_level) or '(空)'}",
        f"可读文档与清单(用 read_doc 打开): {', '.join(docs[:80]) or '(无)'}",
    ]
    if s.tree_truncated:
        lines.append("提示: 目录树过大已截断,更深层的文档可直接用 read_doc 按路径读取。")
    lines += ["", "README(开头):", s.readme or "(无 README)"]
    return "\n".join(lines)


# ---------- 仓库侧工具 ----------

async def repo_overview(ctx: RunContext[AgentDeps]) -> str:
    """仓库概览:元信息、语言占比、顶层结构、可读文档清单与 README 开头。分析从这里开始。"""
    return overview_text(ctx.deps.snapshot)


async def list_tree(ctx: RunContext[AgentDeps], path: str = "", depth: int = 2) -> str:
    """列出目录结构(只列目录与文档/清单文件名,不读内容)。path 为空表示仓库根;depth 取 1–4。"""
    prefix = path.strip().strip("/")
    if prefix:
        prefix += "/"
    depth = max(1, min(int(depth), 4))
    hits = [
        p for p in ctx.deps.snapshot.tree
        if p != prefix and p.startswith(prefix) and p[len(prefix):].rstrip("/").count("/") < depth
    ]
    if not hits:
        return f"(没有 {prefix or '根目录'} 下的结构记录;目录树可能已截断,可直接用 read_doc 按路径读文档)"
    return "\n".join(("d " if p.endswith("/") else "f ") + p for p in hits)


async def read_doc(ctx: RunContext[AgentDeps], path: str) -> str:
    """读取仓库里的文档或工程清单文件(README、docs/*.md、package.json、Cargo.toml、CI 工作流等)。
    源码文件不在可读范围。内容过长时截断。"""
    path = path.strip()
    while path.startswith("./"):
        path = path[2:]
    if not path or ".." in path.split("/") or _vendored(path):
        return f"路径不合法: {path}"
    if not is_doc(path):
        return f"不是可读文档或清单: {path}(只读文档、依赖与构建清单、CI 配置;不读源码)"
    s = ctx.deps.snapshot
    url = f"https://api.github.com/repos/{s.full_name}/contents/{quote(path, safe='/')}"
    try:
        async with _github_client(ctx.deps.github_token) as client:
            r = await client.get(url, params={"ref": s.head_sha}, headers={"Accept": "application/vnd.github.raw"})
            if r.status_code == 404:
                return f"文件不存在: {path}"
            r.raise_for_status()
            return r.text[: config.MAX_DOC_CHARS]
    except httpx.HTTPError as e:
        return f"读取失败: {e}"


async def fetch_github(ctx: RunContext[AgentDeps], kind: str, number: int = 0) -> str:
    """GitHub 只读:kind=issues_list|issue|releases。用于了解项目的外部背景(Issue 讨论、版本变化)。
    请求失败返回错误文本而非抛出——agent 可降级为 [unknown] 证据,循环不中断。"""
    base = f"https://api.github.com/repos/{ctx.deps.snapshot.full_name}"
    try:
        async with _github_client(ctx.deps.github_token) as client:
            if kind == "issue":
                r = await client.get(f"{base}/issues/{number}")
                r.raise_for_status()
                d = r.json()
                return f"#{d['number']} {d['title']}\n{d.get('body') or ''}"[: config.MAX_WEB_CHARS]
            if kind == "issues_list":
                r = await client.get(f"{base}/issues", params={"per_page": 10, "state": "all"})
                r.raise_for_status()
                return "\n".join(f"#{d['number']} [{d['state']}] {d['title']}" for d in r.json())
            if kind == "releases":
                r = await client.get(f"{base}/releases", params={"per_page": 5})
                r.raise_for_status()
                return "\n".join(f"{d.get('tag_name')} ({d.get('published_at', '')[:10]}): {d.get('name') or ''}" for d in r.json())
    except httpx.HTTPError as e:
        return f"获取失败: {e}"
    return f"未知 kind: {kind}(可用: issues_list / issue / releases)"


# ---------- 外部检索工具 ----------

async def web_search(ctx: RunContext[AgentDeps], query: str, max_results: int = 5) -> str:
    """网络搜索(Tavily→Exa→DuckDuckGo 降级链)。
    片段是线索不是证据——引用前必须用 web_fetch 打开源页面核实,归「外部背景」证据。"""
    if ctx.deps.search_chain is None:
        return "未配置搜索后端"
    results = await ctx.deps.search_chain.search(query, max(max_results, 1))
    if not results and ctx.deps.search_chain.last_errors:
        # 全后端失败:透出错误摘要,不让 agent 误判为「无结果」
        return "搜索后端均失败:" + "; ".join(ctx.deps.search_chain.last_errors)
    return websearch.format_results(results)


async def deep_research(ctx: RunContext[AgentDeps], topic: str, max_pages: int = 3) -> str:
    """深度调研:搜索并抓取前 N 页正文蒸馏,多源合并;引用其中 URL 前仍须按证据规则标注。
    适合为「竞品对比/外部背景」收集多源材料;调用消耗计入轮次预算。"""
    if ctx.deps.search_chain is None:
        return "未配置搜索后端"
    return await websearch.deep_research(ctx.deps.search_chain, topic, max(min(max_pages, config.MAX_DEEP_PAGES), 1))


async def web_fetch(ctx: RunContext[AgentDeps], url: str) -> str:
    """打开外部网页并返回正文文本;用于核实链接、术语解释与竞品说法。失败返回错误文本。"""
    if not url.startswith(("http://", "https://")):
        return f"不是 http(s) 链接: {url}"
    try:
        async with _web_client() as client:
            r = await client.get(url)
            r.raise_for_status()
            title = _TITLE.search(r.text)
            head = f"标题: {html.unescape(title.group(1)).strip()}\n" if title else ""
            return f"URL: {url}\n{head}正文:\n{html_to_text(r.text)[: config.MAX_WEB_CHARS]}"
    except httpx.HTTPError as e:
        return f"获取失败: {e}"
