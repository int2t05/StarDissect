# 渲染管线:一次 markdown-it 解析,token 流同时派生
#   1) HTML(围栏整形、Mermaid 容器) 2) h2/h3 章节 + 锚点 3) 跳过代码的纯文本(校验/索引共用)
# 参考:https://markdown-it-py.readthedocs.io/ — token.map 行区间(docs/using.md:229)
import html
import re

from markdown_it import MarkdownIt
from markdown_it.token import Token

# 依据块(> [author] … 等)是旧提示词的产物,报告里不再需要:渲染时整行丢掉,只留正文与术语链接
_EVIDENCE_LINE = re.compile(r"^\s*>\s*\[(author|external|infer|unknown|source)\]\s")
_ARROW = re.compile(r"(-->|-\.->|==>)")
_EDGE_LABEL = re.compile(r"^(\|[^|]*\|)\s*(.*)$")
_BARE_NODE = re.compile(r'^"([^"]+)"$')
_MERMAID_HEAD = re.compile(
    r"^\s*(?:flowchart|graph|sequenceDiagram|classDiagram|stateDiagram(?:-v2)?|erDiagram|gantt|pie|mindmap|journey|timeline|gitGraph)\b"
)

_md = MarkdownIt(
    "commonmark",
    {
        "html": False,
        "xhtmlOut": True,
        "breaks": False,
        "linkify": True,
        "typographer": False,
    },
).enable(["table", "linkify"])
_md.linkify.set({"fuzzy_link": False})
_default_fence = _md.renderer.rules["fence"]


def _strip_evidence(md: str) -> str:
    """丢掉依据块行;普通引用块原样保留。"""
    return "\n".join(line for line in md.split("\n") if not _EVIDENCE_LINE.match(line))


def _normalize_fences(md: str) -> str:
    """围栏整形两步:1) 行中粘连的 ``` 拆到独立行;2) 未闭合围栏在首个空行处闭合,
    防吞其后正文。反引号成对的行内 code span 不受影响。"""
    if re.search(r"[^\n]```", md):  # 存在行中粘连 → 粘连整形
        parts = md.split("```")
        out = [parts[0].rstrip() + "\n\n"]
        for i, seg in enumerate(parts[1:], 1):
            if i % 2 == 1:  # 围栏内部:语言标注与同行内容拆行,收尾换行让 ``` 独占一行
                seg = re.sub(r"^([A-Za-z0-9_#+-]+)[ \t]+(?=\S)", r"\1\n", seg, count=1)
                out.append(seg.rstrip() + "\n")
            else:  # 围栏外文本:前后留空行
                out.append("\n\n" + seg.lstrip("\n") + "\n\n")
        md = "```".join(out)
    if md.count("```") % 2 == 1:
        # 未闭合围栏:在开围栏后的首个空行处闭合,防吞其后正文
        lines = md.split("\n")
        inside = False
        for i, l in enumerate(lines):
            if l.lstrip().startswith("```"):
                inside = not inside
                continue
            if inside and l.strip() == "":
                lines.insert(i, "```")
                break
        else:
            if inside:
                lines.append("```")
        md = "\n".join(lines)
    return md


def _quote_mermaid_labels(src: str) -> str:
    # 确定性规范化:未加引号的节点标签补双引号——标签含 {} 等结构字符时 mermaid 必解析失败,引号内合法
    return re.sub(r'([A-Za-z0-9_]+)\[(?!")([^\]\[\n"]+)\]', r'\1["\2"]', src)


def _mermaid_node(label: str, ids: dict[str, str]) -> str:
    """带引号的裸文字节点 → 标识符["文字"];同一张图里同名节点复用同一个标识符。"""
    if label not in ids:
        ids[label] = f"n{len(ids) + 1}"
    return f'{ids[label]}["{label}"]'


def _fix_mermaid_bare_nodes(src: str) -> str:
    """Mermaid 不认「"命令行" --> "服务"」这种把带引号的文字直接当节点的写法(线上实测报语法错误),
    归一成「n1["命令行"] --> n2["服务"]」。只改含箭头的连线行,其余行原样保留。"""
    ids: dict[str, str] = {}
    out = []
    for line in src.split("\n"):
        stripped = line.strip()
        if not _ARROW.search(stripped):
            out.append(line)
            continue
        indent = line[: len(line) - len(line.lstrip())]
        rebuilt, changed = [], False
        for part in _ARROW.split(stripped):  # [节点, 箭头, 节点, 箭头, …]
            if _ARROW.fullmatch(part):
                rebuilt.append(part)
                continue
            lead, rest = "", part.strip()
            edge = _EDGE_LABEL.match(rest)
            if edge:
                lead, rest = edge.group(1), edge.group(2).strip()
            node = _BARE_NODE.match(rest)
            if node:
                rest = _mermaid_node(node.group(1), ids)
                changed = True
            rebuilt.append(f"{lead} {rest}" if lead else rest)
        out.append(indent + " ".join(rebuilt) if changed else line)
    return "\n".join(out)


def _ensure_mermaid_header(src: str) -> str:
    """模型偶发省略首行图表类型(如直接写 `a["x"] --> b["y"]`),自动补 flowchart LR 避免解析报错。"""
    stripped = src.lstrip()
    if stripped and not _MERMAID_HEAD.match(stripped):
        return "flowchart LR\n" + src
    return src


def _fence_rule(self, tokens, idx, options, env):
    # mermaid 块输出专用容器(前端渲染 + 源码文本后备);其余 fence 走默认 <pre><code>
    # add_render_rule 会把函数绑定到 renderer(首参 self);捕获的默认规则已是绑定方法,调用不传 self
    t = tokens[idx]
    if t.info and t.info.strip() == "mermaid":
        body = html.escape(_ensure_mermaid_header(_fix_mermaid_bare_nodes(_quote_mermaid_labels(t.content))))
        return f'<div class="mermaid">\n{body}</div>\n'
    return _default_fence(tokens, idx, options, env)


_md.add_render_rule("fence", _fence_rule)


def _plain_of_inline(token: Token) -> str:
    # 行内纯文本:跳过行内代码(代码内容不进校验/索引流)
    # 重建的合成 inline token 无 children,直接用 content
    if not token.children:
        return token.content
    parts = []
    for child in token.children:
        if child.type != "code_inline":
            parts.append(child.content)
    return "".join(parts)


def _sections_and_text(tokens: list[Token]) -> tuple[list[dict], str]:
    # 章节:h2 开新章(链=章序),h3 为子节(链=父链/子序);line 取 token.map 首行
    # 同时向 heading_open 注入 id/data-seq 锚点——目录/进度恢复的消费契约
    sections: list[dict] = []
    text_parts: list[str] = []
    h2_idx = h3_idx = -1
    for t in tokens:
        if t.type in ("code_block", "fence"):
            continue  # 图/代码不进纯文本流;mermaid 容器由专用 fence 规则输出
        if t.type == "heading_open" and t.tag in ("h2", "h3"):
            title_t = tokens[tokens.index(t) + 1]
            if t.tag == "h2":
                h2_idx += 1
                h3_idx = -1
                chain = str(h2_idx)
            else:
                h3_idx += 1
                chain = f"{h2_idx}/{h3_idx}" if h2_idx >= 0 else str(h3_idx)
            seq = len(sections)
            t.attrs = {"id": f"sec-{seq}", "data-seq": str(seq)}
            sections.append({
                "seq": seq,
                "level": int(t.tag[1]),
                "title": title_t.content.strip(),
                "line": t.map[0],
                "path_chain": chain,
                "text": "",
            })
            text_parts.append(title_t.content.strip())
        elif t.type == "inline":
            plain = _plain_of_inline(t)
            if sections:
                sections[-1]["text"] = (sections[-1]["text"] + "\n" + plain).strip()
            text_parts.append(plain)
    return sections, "\n".join(p for p in text_parts if p)


def render(markdown: str) -> tuple[str, list[dict], str]:
    """返回 (HTML, 章节链, 跳过代码的纯文本)。章节链元素:seq/level/title/line/path_chain/text。"""
    tokens = _md.parse(_normalize_fences(_strip_evidence(markdown)))
    sections, plain = _sections_and_text(tokens)
    html_out = _md.renderer.render(tokens, _md.options, {})
    return html_out, sections, plain


def compose_sections(sections: list[tuple[str, str]]) -> str:
    """结构化报告节转 Markdown；相邻同名节的前一节为空时只保留后一节。"""
    compact: list[tuple[str, str]] = []
    for title, body in sections:
        if compact and compact[-1][0].strip() == title.strip() and not compact[-1][1].strip():
            compact[-1] = (title, body)
        else:
            compact.append((title, body))
    return "\n\n".join(f"## {title}\n\n{body}" for title, body in compact)
