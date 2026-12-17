"""Reproducible A4 booklets. No uploads, CDN requests or model calls during printing."""

from __future__ import annotations

from base64 import b64encode
from collections import Counter
from functools import lru_cache
from html import escape
import math
import os
from pathlib import Path
import re
import shutil
import sys

ROOT = Path(__file__).resolve().parent
TEMPLATES = ROOT / "print"
KATEX = ROOT / "static" / "vendor" / "katex"
SYSTEM_NAME = "戴博士数理化思维培养学情诊断与错题升华系统"
BOOKS = {
    "report": ("学情诊断报告", "家长与教师", "依据本次所选题目，先看已有步骤，再安排针对性练习。"),
    "original": ("错题重做册", "学生练习", "先独立作答，保留关键步骤。题面存疑的小问只作讨论。"),
    "variant": ("举一反三练习册", "学生练习", "三题可分次完成。图形只作示意，作图时保留必要痕迹。"),
    "key": ("答案与解析", "讲评用册", "先独立完成原题和变式，再按编号核对。发现疑问时请回看原卷。"),
}
STATUS = {"redo": "重做", "review": "复核", "doubt": "题面存疑"}
CTRL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\ud800-\udfff]")
MATH = re.compile(r"(?<!\\)\$\$(.+?)(?<!\\)\$\$|(?<!\\)\$((?:\\.|[^$\n])+?)\$", re.S)


def _text(value) -> str:
    return CTRL.sub("", str(value if value is not None else "")).replace("\r\n", "\n").strip()


def _short(value, cap=72) -> str:
    value = " ".join(_text(value).split())
    return escape(value if len(value) <= cap else value[:cap - 1] + "…")


def _rich(value) -> str:
    # Typeset only explicitly delimited TeX. Raw HTML and arbitrary script stay text.
    text = _text(value)
    bits = []
    end = 0
    for m in MATH.finditer(text):
        bits.append(escape(text[end:m.start()]))
        cls = "math display" if m[1] else "math"
        end = m.end()
        # Keep a following Chinese punctuation mark bound to the equation.
        suffix = ""
        while not m[1] and end < len(text) and text[end] in "，。；？！、：）】》”":
            suffix += text[end]
            end += 1
        bits.append(f'<span class="{cls}" data-suffix="{suffix}">{escape(m[1] or m[2])}</span>')
    bits.append(escape(text[end:]))
    return "".join(bits)


def _number(raw, hi):
    n = float(raw)
    if not math.isfinite(n) or not 0 <= n <= hi:
        raise ValueError("坐标超出画布")
    return round(n, 2)


def _distance(x, y, segment):
    (a, b), (c, d) = segment
    dx, dy = c - a, d - b
    t = min(1, max(0, ((x-a)*dx + (y-b)*dy) / (dx*dx + dy*dy or 1)))
    return math.hypot(x - a - t*dx, y - b - t*dy)


def _label_position(x, y, points, lines, labels, width):
    """Prefer outside corners; avoid covering linework or another vertex label."""
    half = width / 2 + 1
    best = (-math.inf, 0, 0)
    for i in range(12):
        theta = i * math.pi / 6
        u = min(299-half, max(half+1, x + (9+half) * math.cos(theta)))
        v = min(180, max(10, y + 14 * math.sin(theta)))
        score = min((_distance(u, v, ln) for ln in lines), default=15)
        score += min(16, min(math.hypot(u-px, v-py) for px, py in points))
        for a, b, w in labels:
            if abs(u-a) < half + w/2 and abs(v-b) < 15:
                score -= 60
        if score > best[0]:
            best = (score, u, v)
    return tuple(round(q, 2) for q in best[1:])


def figure_svg(code: str) -> str:
    """Parse P name x y; L/D point...; C center radius; T x y text; G cols rows.

    No source text becomes markup, a CSS selector or an SVG path. Invalid commands
    are skipped; a completely unreadable drawing returns the empty string.
    """
    if not isinstance(code, str) or not code.strip():
        return ""
    points, commands, grid = {}, [], ""
    for row in re.split(r"[;\n；]", _text(code[:12000]))[:200]:
        items = row.strip().split()
        if not items:
            continue
        op, values = items[0].upper(), items[1:]
        try:
            if op == "P" and len(values) == 3 and re.fullmatch(r"[\w'′″]{1,5}", values[0]):
                points[values[0]] = _number(values[1], 300), _number(values[2], 190)
            elif op == "G" and len(values) == 2:
                cols, rows = map(int, values)
                if 1 <= cols <= 40 and 1 <= rows <= 30:
                    gap = min(270/cols, 154/rows)
                    x0, y0 = (300-gap*cols)/2, (190-gap*rows)/2
                    path = "".join(f"M{x0+i*gap:.2f} {y0:.2f}v{gap*rows:.2f}" for i in range(cols+1))
                    path += "".join(f"M{x0:.2f} {y0+j*gap:.2f}h{gap*cols:.2f}" for j in range(rows+1))
                    grid = f'<path d="{path}" stroke="#9eabbd" stroke-width=".8" stroke-dasharray="2 2" fill="none"/>'
            elif op in ("L", "D", "T", "C"):
                commands.append((op, values[:64]))
        except (ValueError, OverflowError):
            continue
    shapes, segments, texts, occupied = [], [], [], []

    def label(x, y, word, size, width):
        resized = f' textLength="{width:.2f}" lengthAdjust="spacingAndGlyphs"' if width > 18 else ""
        return (f'<text x="{x:.2f}" y="{y:.2f}" text-anchor="middle" dy=".34em" '
                f'font-size="{size}" fill="#142840" paint-order="stroke" stroke="white" '
                f'stroke-width="2" stroke-linejoin="round"{resized}>{escape(word)}</text>')

    for op, values in commands:
        try:
            if op in ("L", "D") and len(values) >= 2:
                chain = [points[name] for name in values]
                segments.extend(zip(chain, chain[1:]))
                coords = " ".join(f"{x},{y}" for x, y in chain)
                dash = ' stroke-dasharray="5 4"' if op == "D" else ""
                shapes.append(f'<polyline points="{coords}"{dash}/>')
            elif op == "C" and len(values) == 2:
                u, v = points[values[0]]
                radius = _number(values[1], 200)
                shapes.append(f'<circle cx="{u}" cy="{v}" r="{radius}"/>')
            elif op == "T" and len(values) >= 3:
                word = " ".join(values[2:])[:24]
                width = min(248, sum(8 if ord(ch)<128 else 13 for ch in word))
                x = min(299-width/2, max(1+width/2, _number(values[0], 300)))
                y = min(181, max(9, _number(values[1], 190)))
                occupied.append((x, y, width))
                texts.append(label(x, y, word, 14, width))
        except (KeyError, ValueError, OverflowError):
            continue
    if not (points or shapes or grid or texts):
        return ""
    dots = []
    for name, (x, y) in points.items():
        dots.append(f'<circle cx="{x}" cy="{y}" r="2.0" fill="#182f49"/>')
        width = sum(11 if ord(ch)<128 else 15 for ch in name)
        u, v = _label_position(x, y, points.values(), segments, occupied, width)
        occupied.append((u, v, width))
        texts.append(label(u, v, name, 15, width))
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 300 190" role="img" aria-label="题目示意图">'
        + grid + '<g fill="none" stroke="#182f49" stroke-width="1.65" stroke-linejoin="round">'
        + "".join(shapes) + "</g>" + "".join(dots)
        + '<g font-family="Cambria, Times New Roman, Microsoft YaHei, serif">' + "".join(texts) + "</g></svg>"
    )


def _chunk(value, lead="", css=""):
    if not _text(value):
        return ""
    tag = f'<b class="lead">{escape(lead)}</b>' if lead else ""
    return f'<div class="chunk {css}"><div class="copy">{tag}{_rich(value)}</div></div>'


def _block(label, body, hint="", css="", before=False):
    heading = f'<div class="bh"><strong>{label}</strong><span>{hint}</span></div>'
    boundary = ' data-before="yes"' if before else ""
    return f'<article class="block {css}"{boundary}>{heading}{body}</article>'


def _sequence(value):
    return value if isinstance(value, list) else [value] if value else []


def _source(q):
    page = _text(q.get("page"))
    number = _short(q.get("number"), 28)
    ref = _short(q.get("paper_ref"), 16)
    return " · ".join(s for s in [ref, ("上传第 " + _short(page, 6) + " 页") if page else "", number] if s)


def _status(q):
    return q.get("status") if q.get("status") in STATUS else "review"


def _qid(idx):
    return f"Q{idx:02d}"


def _variants(q):
    return [v for v in _sequence(q.get("variants")) if isinstance(v, dict) and _text(v.get("stem"))][:3]


def _exercise(q):
    code = q.get("figure", "")
    figure = figure_svg(code)
    hint = _text(q.get("stem")) or "原题文字待补充，请对照原卷。"
    # Several grid constructions may deliberately share one blank diagram.
    if figure and re.search(r"(?m)^\s*G\s+\d+\s+\d+", code) and all(
            re.search(rf"图\s*{i}", hint) for i in (1, 2, 3)):
        hint = hint.removesuffix("图 1、图 2、图 3 的底图相同，请备三份网格分别作答。")
        copies = "".join(f'<div class="diagram">{figure}<span>图 {i}</span></div>' for i in (1, 2, 3))
        return _chunk(hint) + f'<div class="chunk grids">{copies}</div>'
    if figure and len(hint) < 420 and "$$" not in hint:
        return (f'<div class="chunk with-figure"><div class="copy">{_rich(hint)}</div>'
                f'<div class="diagram">{figure}</div></div>')
    return _chunk(hint) + (f'<div class="chunk diagram separate">{figure}</div>' if figure else "")


def _workbooks(questions, kind):
    for i, q in enumerate(questions, 1):
        ident, src = _qid(i), _source(q)
        state, variants = _status(q), _variants(q)
        note = '　<span class="caution">题面存疑</span>' if state == "doubt" else ""
        if kind == "original":
            yield _block(ident + note, _exercise(q), src, "exercise")
        elif kind == "variant":
            if not variants:
                yield _block(ident, _chunk("暂无可用变式，请核对原题并补充练习。"), src, "notice")
            hint = _short(q.get("topic"), 42)
            if _text(q.get("paper_ref")):
                hint = "　".join(part for part in [src, hint] if part)
            for j, variant in enumerate(variants, 1):
                yield _block(f"{ident}　变式{'一二三'[j-1]}", _exercise(variant),
                             hint or src, "exercise", j == 1)
        else:
            body = _chunk(q.get("solution") or "本题暂无解析，请对照原卷复核。", "原题")
            if state == "doubt":
                body += _chunk(q.get("diagnosis"), "题面核验", "warning")
            for j, v in enumerate(variants):
                body += _chunk(v.get("solution") or "本题答案待复核。", "变式" + "一二三"[j])
            body += _chunk(q.get("tip"), "追问", "prompt")
            yield _block(ident + "　" + _short(q.get("topic"), 30) + note, body, src, "solution")


def _provenance(data):
    """Optional source list and page-reading audit, including pages with no selected questions."""
    sources = "".join(_chunk(s) for s in _sequence(data.get("sources")) if isinstance(s, str))
    if sources:
        yield _block("试卷来源", sources, "题目旁的卷号对应下列试卷。", "observations")
    labels = {"checked": "已识别", "partial": "部分识别", "unreadable": "无法辨认"}
    rows = []
    for item in _sequence(data.get("coverage")):
        if not isinstance(item, dict):
            continue
        page = item.get("page")
        if type(page) is not int or page < 1:
            continue
        state = _text(item.get("status"))
        numbers = _text(item.get("numbers")) or "未读到题号"
        label = labels.get(state, "待核对")
        rows.append(_chunk(f"{label}　{numbers}", f"上传第 {page} 页",
                           "" if state == "checked" else "warning"))
    if rows:
        yield _block("逐页识别", "".join(rows), "仅列出 AI 读到的题号，印前请对照原卷核查遗漏。", "coverage")


def _report(data, questions):
    count = Counter(_status(q) for q in questions)
    metrics = "".join(
        f'<div><b>{n}</b>{label}</div>' for n, label in (
            (len(questions), "入选题目"), (count["redo"], "重做"), (count["review"], "复核"),
            (count["doubt"], "题面存疑"),
        )
    )
    body = '<div class="chunk metrics">' + metrics + '</div>'
    body += _chunk(data.get("summary") or "本次没有可用的总体评价，请先核对原卷。")
    yield _block("本次观察", body, "各类计数仅指入选题目，不代表卷面得分。", "overview")
    yield from _provenance(data)
    topics = Counter(_text(q.get("topic")) for q in questions if _status(q) == "redo" and _text(q.get("topic")))
    repeat = [(topic, n) for topic, n in topics.most_common(4) if n > 1]
    if repeat:
        topic_lines = []
        for topic, n in repeat:
            ids = [_qid(i) for i, q in enumerate(questions, 1)
                   if _status(q) == "redo" and _text(q.get("topic")) == topic]
            topic_lines.append(_chunk(f"{topic}　{n} 题　" + "、".join(ids)))
        yield _block("重复出现的知识点", "".join(topic_lines), "只统计建议重做的题目。", "observations")
    for label, name, cls in [("卷面显示的长处", "strengths", ""), ("需要核对的信息", "warnings", "warning"),
                             ("下一步建议", "suggestions", "")]:
        content = "".join(_chunk(item, css=cls) for item in _sequence(data.get(name)) if _text(item))
        if content:
            yield _block(label, content, "", "observations")
    if not questions:
        return
    for i, q in enumerate(questions, 1):
        tag = STATUS[_status(q)]
        title = f'{_qid(i)}　{_short(q.get("topic") or "知识点待核", 32)}'
        source = _source(q)
        body = (_chunk(q.get("student_answer"), "卷面作答") + _chunk(q.get("evidence"), "依据")
                + _chunk(q.get("diagnosis"), "分析") + _chunk(q.get("tip"), "练习建议", "prompt"))
        side = (source + "　" if source else "") + f'<b class="flag {_status(q)}">{tag}</b>'
        yield _block(title, body or _chunk("暂缺诊断依据，请对照原卷。"), side, "diagnosis")

    selected = [(i, q) for i, q in enumerate(questions, 1) if _status(q) != "doubt"]
    # Maintain numbering from the student books. A suspect question is never scored.
    selected.sort(key=lambda item: (_status(item[1]) != "redo", -topics[_text(item[1].get("topic"))]))
    if not selected:
        yield _block("先核对原卷", _chunk("本次仅有题面存疑的内容。先确认原卷数据和条件，再安排复测，不据此给学生评分。"))
        return
    ids = [_qid(i) for i, q in selected[:6]]
    first_ids = "、".join(ids[:3])
    later_ids = "、".join(ids[3:]) if len(ids)>3 else first_ids
    with_sets = [_qid(i) for i, q in selected if len(_variants(q)) == 3][:6]
    source_sets = "、".join(with_sets)
    focus = [q.get("topic") for _, q in selected if q.get("topic")]
    focus = "、".join(dict.fromkeys(str(s)[:42] for s in focus[:3]))
    intro = "每次建议 15 至 25 分钟。先重做，再换题，最后独立复测。题面存疑的题不计入复测。"
    if focus:
        intro += "本轮先关注 " + focus + "。"
    yield _block("两周复练安排", _chunk(intro), "以下为可调整的建议", "plan-title", before=True)
    plan = [
        ("第 1 至 2 天", "独立重做", f"在原题册中找到 {first_ids}。合上答案，圈出条件和所求，保留完整过程。"),
        ("第 3 至 4 天", "定位错因", f"查看 {later_ids}，先试做再核对解析。标记最先出现分歧的一步，区分概念、列式和计算。"),
        ("第 5 至 7 天", "说清理由", "从本周需要提示的题中选一道。合卷讲清每一步的依据，再用自己的话写一句检查方法。"),
        ("第 8 至 9 天", "换题应用", f"在练习册中选做 {source_sets} 的变式一。记录独立完成的题号。" if with_sets else "找同一知识点的另一道题，先预测解题方法，再独立作答。"),
        ("第 10 至 11 天", "比较条件", "完成相应的变式二。对比题目中改变的条件，指出哪一步需要调整。" if with_sets else "比较两道题的条件和所求，解释哪些步骤需要调整。"),
        ("第 12 天", "回看记录", "核对计算、理由和末行答案。把仍需提示的一步单独写下来，保留新题做复测。"),
        ("第 13 至 14 天", "独立复测", "任选保留的变式三，独立作答后再核对。目标是能说出依据，过程完整，答案对应所求。" if with_sets else "重做本轮练过的题。目标是能说出依据，过程完整，答案对应所求。"),
    ]
    for day, task, line in plan:
        yield _block(day + "　" + task, _chunk(line), "", "plan-step")
    record = ('<div class="chunk tracker"><table><thead><tr><th>题号</th><th>第一次卡住的步骤</th>'
              '<th>复测日期</th><th>独立完成 / 仍需提示</th></tr></thead>'
              '<tbody>' + "<tr><td></td><td></td><td></td><td></td></tr>" * 3 + "</tbody></table></div>")
    yield _block("复测记录", record, "用题号即可在四册中找到同一组题。", "tracking")


@lru_cache(maxsize=1)
def _katex():
    css = (KATEX / "katex.min.css").read_text("utf-8")
    js = (KATEX / "katex.min.js").read_text("utf-8")

    def font(m):
        path = KATEX / "fonts" / m.group(1)
        payload = b64encode(path.read_bytes()).decode("ascii")
        return 'src:url("data:font/woff2;base64,' + payload + '") format("woff2")'

    css = re.sub(r'''src:url\(["']?fonts/([\w.-]+\.woff2)["']?\)[^;}]*''', font, css)
    if "fonts/" in css or "</script" in js.lower():
        raise RuntimeError("本地 KaTeX 资源异常，请重新安装应用内附带的字体。")
    return css, js


def render_html(data: dict, kind: str) -> str:
    """One self-contained, network-independent document, including math fonts."""
    if kind not in BOOKS:
        raise ValueError("未知的导出类型。")
    title, audience, note = BOOKS[kind]
    questions = [q for q in _sequence(data.get("questions")) if isinstance(q, dict) and q.get("status") != "skip"]
    if kind == "report":
        parts = list(_report(data, questions))
    else:
        parts = list(_workbooks(questions, kind))
    if not questions:
        parts.append(_block("暂无入选题目", _chunk("当前没有可打印的题目。请检查原卷、识别情况和题目选择。")))
    if kind != "report" and _sequence(data.get("warnings")):
        note += " 部分信息待复核，详见学情报告。"
    if kind == "variant":
        n = sum(len(_variants(q)) for q in questions)
        if n != 3 * len(questions):
            note = f"当前含 {n} 道变式，部分题组尚未补齐。请核对原题后再练习。"
    student = _short(data.get("student") or "学生", 18)
    meta = "　·　".join(_short(data.get(k), 16) for k in ["grade", "subject", "date"] if data.get(k))
    exam = _short(data.get("title") or "近期试卷", 46)
    if kind in ("original", "variant"):
        footer = '练习日期<i></i>　独立完成<i class="count"></i>题　下次再练<i></i>'
    elif kind == "report":
        footer = "仅依据所选试卷整理，不据此推断排名或长期能力。"
    else:
        footer = "AI 辅助整理，讲评前请核实原题条件与关键结论。"
    math_css, math_js = _katex()
    css = (TEMPLATES / "print.css").read_text("utf-8")
    script = (TEMPLATES / "print.js").read_text("utf-8")
    return f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'nonce-localpaper'; style-src 'unsafe-inline'; font-src data:; img-src data:; base-uri 'none'; form-action 'none'">
<title>{student} · {title} · {SYSTEM_NAME}</title>
<style>{math_css}</style><style>{css}</style></head>
<body class="{kind}">
<template id="sheet"><section class="sheet">
<header><div class="meta"><span>{audience}　/　{student}</span><span>{meta}</span></div>
<div class="heading"><h1>{title}</h1><span>{exam}</span></div>
<div class="note">{note}</div></header><main></main>
<footer><strong>{SYSTEM_NAME}</strong><span>{footer}</span><b class="folio"></b></footer></section></template>
<div id="pages"></div><div id="input">{"".join(parts)}</div>
<script nonce="localpaper">{math_js}</script><script nonce="localpaper">{script}</script></body></html>"""


def _browser():
    """Use a known installed browser. The caller never supplies executable paths."""
    candidates = []
    if os.name == "nt":
        for folder in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
            if os.getenv(folder):
                root = Path(os.environ[folder])
                candidates.extend([root / "Google/Chrome/Application/chrome.exe",
                                   root / "Microsoft/Edge/Application/msedge.exe"])
    if sys.platform == "darwin":
        candidates += [Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
                       Path("/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge")]
    for file in candidates:
        if file.is_file():
            return str(file)
    return shutil.which("google-chrome") or shutil.which("chromium") or shutil.which("msedge")


def export_pdf(data: dict, kind: str) -> bytes:
    """Return a rendered A4 PDF. Each print job has an isolated browser profile."""
    from playwright.sync_api import sync_playwright
    document = render_html(data, kind)
    with sync_playwright() as play:
        path = _browser()
        if not path and not Path(play.chromium.executable_path).exists():
            raise RuntimeError("找不到可用于打印的浏览器，请安装 Chrome 或 Edge。")
        browser = play.chromium.launch(
            executable_path=path, headless=True, chromium_sandbox=os.name == "nt",
            args=["--disable-background-networking", "--disable-component-update", "--disable-extensions",
                  "--disable-sync", "--no-first-run", "--no-default-browser-check"],
        )
        try:
            context = browser.new_context(offline=True, service_workers="block")
            context.route("**/*", lambda route: route.abort())
            page = context.new_page()
            page.emulate_media(media="print")
            page.set_content(document, wait_until="load", timeout=60000)
            layout = page.evaluate("() => window.paperReady")
            if not layout or not layout.get("ok"):
                raise RuntimeError("有内容超出页面，请检查过长的题干或公式。")
            return page.pdf(format="A4", prefer_css_page_size=True, print_background=True, tagged=True)
        finally:
            browser.close()

