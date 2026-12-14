# 分析 agent:仓库快照(GitHub API,不克隆)→ 原理导读 → 落库
import asyncio
import json
import logging
import re

import nh3
from pydantic import BaseModel, Field
from pydantic_ai import Agent
from pydantic_ai.exceptions import UsageLimitExceeded
from pydantic_ai.usage import UsageLimits

from app import config
from app.agents import prompts, tools, websearch
from app.db import insert_report
from app.render import pipeline, validator
from app.search import indexer
from app.tasks.queue import TaskLimited

logger = logging.getLogger("stardissect.agent")

# 消毒白名单:报告 HTML 存库前执行;rel 由 nh3 link_rel 自动管理,不入白名单
CLEAN_TAGS = {"div", "span", "code", "pre", "a", "p", "h1", "h2", "h3", "h4", "ul", "ol", "li",
              "table", "thead", "tbody", "tr", "th", "td", "blockquote", "br", "hr", "em", "strong",
              "figure", "figcaption", "mark", "details", "summary"}
CLEAN_ATTRS = {tag: {"class", "data-ref", "data-refs", "data-url", "id", "data-seq"} for tag in CLEAN_TAGS}
CLEAN_ATTRS["a"] |= {"href"}

# 报告结构契约:与 prompts.ANALYZER_INSTRUCTIONS 的章节清单逐字一致
LEAD_SECTION = "项目定位"
FIVE_SECTIONS = (
    "01 编程语言与代码品味",
    "02 系统架构与计算机底层",
    "03 AI 与大模型工程",
    "04 产品思维与 UI/UX 设计",
    "05 开发工具与工程环境",
)
MAX_MERMAID = 2
MAX_CHARS = 1200  # 正文上限(去空白后的纯文本字数;表格与依据块不计)
_LIST_PREFIX = re.compile(r"^\s*(?:\d+[.、)）]|[(（]\d+[)）])\s*")


def canonical_title(title: str) -> str:
    """章节标题归一:模型爱在标题前加「1.」「2、」这类列表序号,或给约定标题加后缀。
    去掉序号;与约定标题只差后缀的,收敛到约定标题。实测第一版提示词就踩了这个坑。"""
    t = _LIST_PREFIX.sub("", title.strip(), count=1)
    for name in (LEAD_SECTION, *FIVE_SECTIONS):
        if t == name or t.startswith(name):
            return name
    return t

ANALYZER_TOOLS = [tools.repo_overview, tools.list_tree, tools.read_doc, tools.fetch_github,
                  tools.web_search, tools.deep_research, tools.web_fetch]


class Section(BaseModel):
    title: str
    body: str = Field(description="Markdown 正文,含证据块语法")


class ReportDraft(BaseModel):
    tagline: str = Field(default="", description="一句话说清它是什么,40 字以内")
    sections: list[Section] = Field(min_length=1)


def _build_model(settings: dict):
    """按配置构建模型:ai_base_url 存在→OpenAI 兼容端点(自定义网关);否则按前缀走官方默认。"""
    model = settings.get("ai_model", "")
    api_key = settings.get("ai_api_key", "")
    base_url = settings.get("ai_base_url", "")
    if not model:
        raise RuntimeError("未配置 AI_MODEL")
    if base_url:
        from pydantic_ai.models.openai import OpenAIChatModel
        from pydantic_ai.providers.openai import OpenAIProvider

        return OpenAIChatModel(model, provider=OpenAIProvider(base_url=base_url, api_key=api_key))
    import os

    if model.startswith("openai:"):
        os.environ["OPENAI_API_KEY"] = api_key
    elif model.startswith("anthropic:"):
        os.environ["ANTHROPIC_API_KEY"] = api_key
    else:
        raise ValueError(f"不支持的模型前缀: {model}")
    return model


def _typography_check(plain: str) -> dict:
    # 中文排版校验:违规标记不阻断;校验器异常→标注未校验
    try:
        violations = validator.validate(plain)
        return {"status": "checked", "violations": violations[:50]}
    except Exception as e:  # noqa: BLE001 —— 校验器故障不影响报告落库
        return {"status": "unchecked", "error": f"{type(e).__name__}"}


def _structure_check(md: str, sections: list[dict], plain: str = "") -> dict:
    """产物结构校验:定位必须存在、五板块至少命中一个、顺序正确、没有自造章节、Mermaid 与字数不超量。
    违规只记录不阻断。"""
    h2 = [s["title"].strip() for s in sections if s.get("level", 2) == 2]
    picked = [t for t in h2 if t in FIVE_SECTIONS]
    covered = [t for t in FIVE_SECTIONS if t in picked]
    unknown = [t for t in h2 if t != LEAD_SECTION and t not in FIVE_SECTIONS]
    mermaid_blocks = md.count("```mermaid")
    heading_counts = {f"h{level}": sum(s.get("level", 2) == level for s in sections) for level in (2, 3)}
    chars = len(re.sub(r"\s+", "", plain))
    issues = []
    if LEAD_SECTION not in h2:
        issues.append(f"缺主章节: {LEAD_SECTION}")
    if not covered:
        issues.append("五板块均未覆盖")
    if picked != covered:
        issues.append("五板块顺序错误")
    if unknown:
        issues.append("自造主章节: " + "、".join(unknown))
    if mermaid_blocks > MAX_MERMAID:
        issues.append(f"Mermaid 超过 {MAX_MERMAID} 张")
    if chars > MAX_CHARS:
        issues.append(f"正文 {chars} 字,超过 {MAX_CHARS} 字")
    return {"covered_sections": covered, "unknown_sections": unknown, "mermaid_blocks": mermaid_blocks,
            "heading_counts": heading_counts, "chars": chars, "issues": issues}


def persist_report(conn, repo_id: int, task_id: int | None, commit_anchor: str, draft: ReportDraft) -> int:
    """报告落库单事务:报告 + 章节 + 检索索引;每仓库一份。返回报告 id。"""
    if conn.execute("SELECT 1 FROM repos WHERE id=?", (repo_id,)).fetchone() is None:
        raise TaskLimited("仓库已被移出,报告丢弃")  # 分析期间用户删除了报告
    md = pipeline.compose_sections([(canonical_title(s.title), s.body) for s in draft.sections])
    html, sections, plain = pipeline.render(md)
    html = nh3.clean(html, tags=CLEAN_TAGS, attributes=CLEAN_ATTRS, url_schemes={"http", "https", "mailto"})
    meta = {"commit_anchor": commit_anchor, "tagline": draft.tagline.strip()[:60],
            "typography_check": _typography_check(plain),
            "structure_check": _structure_check(md, sections, plain)}
    report_id = insert_report(conn, repo_id, task_id, commit_anchor, md, html,
                              json.dumps(sections, ensure_ascii=False), json.dumps(meta, ensure_ascii=False))
    for s in sections:
        cur = conn.execute(
            "INSERT INTO report_sections(report_version_id, seq, title, path_chain, text_content) VALUES (?,?,?,?,?)",
            (report_id, s["seq"], s["title"], s["path_chain"], s["text"]),
        )
        indexer.index_section(conn, cur.lastrowid, s["title"], s["text"])
    conn.commit()
    return report_id


async def run_task(conn, task, repo) -> tuple[str, int]:
    """队列 executor 契约:成功生成报告;触达限额/流程性终止 raise TaskLimited。"""
    settings = config.load_settings(conn)
    model = _build_model(settings)
    snapshot = await tools.fetch_snapshot(repo["full_name"], settings.get("github_token"))
    analyzer = Agent(
        model, output_type=ReportDraft, instructions=prompts.ANALYZER_INSTRUCTIONS,
        tools=ANALYZER_TOOLS, deps_type=tools.AgentDeps,
        model_settings={"max_tokens": config.MODEL_MAX_TOKENS}, retries=3,
    )
    deps = tools.AgentDeps(snapshot=snapshot, github_token=settings.get("github_token"),
                           search_chain=websearch.build_chain(settings))
    prompt = f"仓库: {repo['full_name']}\n先调用 repo_overview 了解项目,再按需读文档、检索核实,产出完整中文报告。"
    try:
        async with asyncio.timeout(task["time_limit_sec"]):
            result = await analyzer.run(prompt, deps=deps, usage_limits=UsageLimits(request_limit=task["turn_limit"]))
    except (UsageLimitExceeded, TimeoutError) as e:
        raise TaskLimited("轮次上限" if isinstance(e, UsageLimitExceeded) else "任务超时") from e
    report_id = persist_report(conn, repo["id"], task["id"], snapshot.head_sha, result.output)
    from app import site  # 延迟导入:persist_report 被测试直调,重建钩子只属于任务执行路径

    site.schedule_rebuild()
    return "ok", report_id
