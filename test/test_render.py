# 渲染管线测试:依据块丢弃、围栏与 Mermaid 整形、token map→章节链、纯文本抽取
from app.render import pipeline


def _sections(md):
    return pipeline.render(md)


def _mermaid(md):
    """取出渲染后 mermaid 容器里的源码文本(反转义实体)。"""
    html, _, _ = _sections(md)
    body = html.split('<div class="mermaid">\n', 1)[1].split("</div>", 1)[0]
    return body.replace("&quot;", '"').replace("&gt;", ">").replace("&lt;", "<").replace("&amp;", "&")


def test_evidence_lines_are_dropped():
    # 依据块(旧提示词的产物)整行丢掉,不留折叠块也不留文字;普通引用块保留
    md = "\n".join([
        "结论:鉴权在中间件层完成。",
        "> [author] 见官方说明 (https://example.com/post, 2026-10-01)",
        "> [external] 相关讨论 (https://github.com/o/r/issues/7, 2026-10-02)",
        "> [infer] 该设计为兼容多租户而设",
        "> [source] internal/auth/middleware.py:42-58",
        "> [unknown] 两处实现相互矛盾",
        "",
        "> 普通引用,不是依据块",
    ])
    html, _, text = _sections(md)
    assert "details" not in html and "example.com" not in html and "middleware.py" not in html
    assert "结论:鉴权在中间件层完成" in html and "普通引用,不是依据块" in html
    assert "example.com" not in text and "普通引用" in text


def test_normalize_fences_inline_block():
    # 模型把围栏写进段落句中:整形后成为独立 mermaid 块,正文两段保留
    md = "回顾全仓。```mermaid graph LR\n    Q1[\"需求\"] --> A1[\"方案\"]\n``` 可迁移经验如下。"
    html, _, _ = _sections(md)
    assert "回顾全仓。" in html and "可迁移经验" in html
    assert html.count('<div class="mermaid">') == 1


def test_unclosed_fence_closed_at_blank_line():
    # 未闭合围栏:在首个空行处自动闭合,其后正文不被吞
    md = "正文前。\n```mermaid\ngraph LR\n    Q1[\"需求\"]\n\n术语:SSG 是静态站点生成。\n正文后。"
    html, _, text = _sections(md)
    assert "术语:SSG 是静态站点生成" in html and "正文后" in html
    assert "术语:SSG" in text


def test_mermaid_bare_quoted_nodes_are_normalized():
    # 线上实测报语法错误的写法:把带引号的文字直接当节点。归一成 标识符["文字"],同名节点复用标识符
    src = (
        "flowchart LR\n"
        '  "命令行与第三方脚本" --> "本地 HTTP 服务"\n'
        '  "QML 界面" --> "Python 业务层"\n'
        '  "本地 HTTP 服务" --> "Python 业务层"\n'
        '  "Python 业务层" --> "引擎子进程<br/>JSON 往返"'
    )
    out = _mermaid(f"```mermaid\n{src}\n```").rstrip("\n")
    assert out == (
        "flowchart LR\n"
        '  n1["命令行与第三方脚本"] --> n2["本地 HTTP 服务"]\n'
        '  n3["QML 界面"] --> n4["Python 业务层"]\n'
        '  n2["本地 HTTP 服务"] --> n4["Python 业务层"]\n'
        '  n4["Python 业务层"] --> n5["引擎子进程<br/>JSON 往返"]'
    )


def test_mermaid_bare_nodes_with_edge_label_and_valid_lines_untouched():
    out = _mermaid("```mermaid\nflowchart LR\n  \"A\" -->|\"事件\"| \"B\"\n  cli[\"命令行\"] --> core[\"业务层\"]\n```")
    assert out.splitlines()[1] == '  n1["A"] --> |"事件"| n2["B"]'
    assert out.splitlines()[2] == '  cli["命令行"] --> core["业务层"]'  # 已合法的行原样保留


def test_mermaid_unquoted_labels_get_quotes():
    # 标签含花括号等结构字符时必须加引号,否则 mermaid 解析失败
    out = _mermaid("```mermaid\nflowchart LR\n  A[请求 {id}] --> B[响应]\n```")
    assert 'A["请求 {id}"] --> B["响应"]' in out


def test_heading_map_builds_section_chain():
    md = "# 顶题\n\nintro\n\n## 系统设计\n\n内容甲\n\n### 数据流\n\n内容乙\n\n## 方案取舍\n\n内容丙"
    _, sections, _ = _sections(md)
    # h2 为章节,h3 为其子层级;path_chain=父序号链;line 来自 token map
    assert [s["title"] for s in sections] == ["系统设计", "数据流", "方案取舍"]
    assert sections[0]["line"] == 4  # 0 基,markdown-it map
    assert sections[1]["path_chain"] == "0/0" and sections[1]["seq"] == 1
    assert sections[2]["path_chain"] == "1" and sections[2]["seq"] == 2


def test_composed_report_keeps_nested_subheadings():
    md = pipeline.compose_sections([
        ("系统设计", "整体由两个部分组成。\n\n### 写入路径\n\n写入先落日志,再更新索引。"),
    ])

    html, sections, _ = pipeline.render(md)
    assert [section["level"] for section in sections] == [2, 3]
    assert [section["path_chain"] for section in sections] == ["0", "0/0"]
    assert '<h2 id="sec-0"' in html and '<h3 id="sec-1"' in html


def test_compose_sections_drops_an_empty_adjacent_duplicate_heading():
    # agent 产出的空同名节与实节相邻时,落库前只保留实节
    md = pipeline.compose_sections([
        ("定位概览", ""),
        ("定位概览", "实际内容"),
        ("定位概览", "后续同名内容"),
    ])

    assert md.count("## 定位概览") == 2
    html, sections, _ = pipeline.render(md)
    assert [section["title"] for section in sections] == ["定位概览", "定位概览"]
    assert html.count("<h2") == 2
    assert sections[0]["text"] == "定位概览\n实际内容"
    assert pipeline.compose_sections([("同名", "已有正文"), ("同名", "后续正文")]).count("## 同名") == 2


def test_plain_text_skips_code():
    md = "段落甲 `inline_code` 尾\n\n```python\nx = 'block_code'\n```\n\n段落乙"
    _, _, text = _sections(md)
    assert "段落甲" in text and "段落乙" in text
    assert "inline_code" not in text and "block_code" not in text


def test_heading_anchors_injected():
    # h2/h3 必须带 id/data-seq,供目录/进度消费
    md = "## 系统设计\n\n内容\n\n### 数据流\n\n内容乙"
    html, sections, _ = _sections(md)
    assert 'data-seq="0"' in html and 'id="sec-0"' in html and 'data-seq="1"' in html


def test_mermaid_block_marked():
    # mermaid fence 输出专用容器(前端渲染 + 源码文本后备);严格断言防宽松误报
    md = "## 图\n\n```mermaid\ngraph TD; A-->B;\n```"
    html, _, _ = _sections(md)
    assert '<div class="mermaid">' in html
    assert '<pre><code class="mermaid' not in html


def test_raw_html_is_escaped():
    html, _, _ = _sections("<script>alert(1)</script>")

    assert "<script>" not in html
    assert "&lt;script&gt;" in html


def test_profile_enables_tables_and_autolinks_but_not_strikethrough():
    html, _, _ = _sections("~~text~~\n\n| col |\n| --- |\n| val |\n\nhttps://example.com/docs")

    assert "<table>" in html
    assert "<s>" not in html
    assert "~~text~~" in html
    assert '<a href="https://example.com/docs">https://example.com/docs</a>' in html


def test_markdown_keeps_dotted_names_as_plain_text():
    html, _, _ = _sections("CLAUDE.md Character.AI")

    assert "CLAUDE.md" in html
    assert "Character.AI" in html
    assert 'href="http://claude.md"' not in html.lower()
    assert 'href="http://character.ai"' not in html.lower()


def test_unsafe_link_schemes_are_not_rendered():
    html, _, _ = _sections("[click](javascript:alert(1))")

    assert 'href="javascript:' not in html.lower()


def test_typography_validator_rules():
    from app.render import validator

    v = validator.validate("这是GitHub直连的内容,测试。\n中文english混排\n第3章起点\n")
    rules = {x["rule"] for x in v}
    assert "UX-16 中英文间距" in rules  # 第 2 行「中文english」
    assert "UX-17 数字中文间距" in rules  # 第 3 行「第3章」
    # 白名单行豁免:含 GitHub 的行不报中英间距
    assert not [x for x in v if x["line"] == 1 and x["rule"].startswith("UX-16")]
