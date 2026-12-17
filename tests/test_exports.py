"""Synthetic-only PDF and SVG checks. Run python -m unittest discover -s tests."""
from __future__ import annotations

import importlib.util
import re
import unittest
from xml.etree import ElementTree as ET

from exports import BOOKS, export_pdf, figure_svg, render_html


def synthetic():
    figure = "P A 145 20; P B 30 158; P C 248 158; P D 145 158; L A B C A; D A D; T 74 80 4"
    def question(i):
        return {
            "page": 1, "number": str(i), "topic": "角平分线与三角形的面积",
            "status": ["redo", "review", "doubt", "skip"][i-1],
            "stem": "如图，在 $\\triangle ABC$ 中，$AD$ 平分 $\\angle BAC$，$AB = AC = 5$，"
                    "$BC = 6$。求 $AD$ 以及 $\\triangle ABC$ 的面积。题目标识" + str(i),
            "solution": "原题解答标识" + str(i) + "。由等腰三角形三线合一，$AD\\perp BC$，"
                        "$BD=DC=3$。由勾股定理，$AD=\\sqrt{5^2-3^2}=4$。面积为 $$S=\\frac{6\\times4}2=12$$",
            "figure": figure if i == 1 else "",
            "student_answer": "原作答标识" + str(i),
            "evidence": "先写出等腰三角形的三线合一。", "diagnosis": "尚未求出最后的面积。",
            "tip": "面积公式中采用哪一条边为底？",
            "variants": [
                {"stem": f"变式标识{j}。已知直角三角形两直角边长分别为 $3$ 和 $4$，求斜边长。",
                 "solution": f"变式答案标识{j}。勾股定理给出 $\\sqrt{{3^2+4^2}}=5$。", "figure": ""} for j in range(1,4)]
        }
    return {
        "student":"小明","title":"单元练习 · 期中复习","grade":"八年级上","subject":"数学","date":"2026-12-17",
        "summary":"先补全面积计算的最后一步，再做迁移练习。","strengths":["会在等腰三角形中利用对称性。"],
        "suggestions":["重做时先标明底和高。"],"warnings":["部分卷面字迹不清，需回看原卷。"],
        "questions":[question(i) for i in range(1,5)]
    }


class PrintUnits(unittest.TestCase):
    def test_diagram(self):
        source = 'G 10 7\nP A 40 18; P B 90 60; P C 48 52; L A B C A; C A 15; D A C; T 90 28 45°'
        svg = figure_svg(source)
        ET.fromstring(svg)
        self.assertIn("stroke-dasharray", svg)
        self.assertIn("45°", svg)
        self.assertIn("M40.00 18.00", svg)
        self.assertEqual(figure_svg("P B nan 10; P C 10 inf; L B C; <svg>"), "")
        self.assertNotIn("<script", figure_svg("T 30 25 <script>evil</script>"))
        self.assertEqual(figure_svg(""), "")

    def test_no_answers_in_exercises_or_skipped_material(self):
        data = synthetic()
        for kind in BOOKS:
            html = render_html(data,kind)
            self.assertNotIn("原题解答标识4",html)
            self.assertNotIn("题目标识4",html)
            self.assertNotIn("原作答标识4",html)
            self.assertNotIn('url(fonts/',html)
            if kind in ("original", "variant"):
                for item in ["原题解答标识", "原作答标识", "变式答案标识", "尚未求出最后的面积"]:
                    self.assertNotIn(item, html)
            if kind == "variant":
                self.assertEqual(html.count("变式标识"),9)
            if kind == "key":
                self.assertEqual(html.count("变式答案标识"),9)

    def test_no_unescaped_markup(self):
        data = synthetic()
        data["student"] = '<script>alert(44)</script>'
        data["questions"][0]["stem"] = '<img src=x onerror=alert(42)>$\\href{https://test.invalid}{x}$'
        html = render_html(data,"original")
        self.assertNotIn("<script>alert(44)",html)
        self.assertNotIn("<img src=x",html)
        self.assertIn("default-src 'none'",html)
        self.assertIn("暂无入选题目",render_html({},"report"))
        with self.assertRaises(ValueError):
            render_html(data,"../../other")

    def test_optional_provenance(self):
        data = synthetic()
        original = render_html(data, "report")
        self.assertNotIn("逐页识别", original)
        self.assertNotIn("试卷来源", original)
        self.assertEqual(original, render_html({**data, "coverage": [], "sources": []}, "report"))
        data["sources"] = ["卷1 · 12月3日 · 单元练习", "卷2 · 12月7日 · <复习>"]
        data["questions"][0]["paper_ref"] = "卷1"
        data["questions"][1].update(number="1", paper_ref="卷2")
        data["coverage"] = [
            {"page":1, "status":"checked", "numbers":"1–12"},
            {"page":2, "status":"partial", "numbers":"第14题、<15>"},
            {"page":3, "status":"unreadable", "numbers":""}
        ]
        for kind in BOOKS:
            html = render_html(data, kind)
            for ref in ("卷1", "卷2"):
                self.assertIn(ref+" · 上传第 1 页 · 1", html)
            if kind == "report":
                for value in ("逐页识别", "仅列出 AI 读到的题号", "试卷来源", "12月7日 · &lt;复习&gt;",
                              "已识别　1–12", "部分识别　第14题、&lt;15&gt;", "无法辨认　未读到题号"):
                    self.assertIn(value, html)
            else:
                for value in ("逐页识别", "未读到题号", "12月7日 ·"):
                    self.assertNotIn(value, html)


@unittest.skipUnless(importlib.util.find_spec("playwright") and importlib.util.find_spec("pymupdf"),
                     "PDF smoke test needs Playwright and PyMuPDF")
class RenderedBooks(unittest.TestCase):
    def test_report_with_sources_and_unreadable_page(self):
        import pymupdf
        data = synthetic()
        data["questions"] = []
        data["sources"] = ["卷1 · 2026-12-17 · 章节练习"]
        data["coverage"] = [{"page":1, "status":"unreadable", "numbers":""}]
        with pymupdf.open(stream=export_pdf(data, "report"), filetype="pdf") as doc:
            text = re.sub(r"\s+", "", "".join(page.get_text() for page in doc))
            for value in ("逐页识别", "上传第1页", "无法辨认", "未读到题号", "试卷来源", "章节练习", "暂无入选题目"):
                self.assertIn(value, text)

    def test_four_books(self):
        import pymupdf
        data = synthetic()
        data["title"] = "八年级第一学期数学期中复习与错题回顾" * 4
        name = "戴博士数理化思维培养学情诊断与错题升华系统"
        for kind in BOOKS:
            pdf=export_pdf(data,kind)
            self.assertTrue(pdf.startswith(b"%PDF"))
            with pymupdf.open(stream=pdf, filetype="pdf") as file:
                self.assertIn(name, file.metadata["title"])
                full = ""
                for sheet in file:
                    self.assertAlmostEqual(sheet.rect.width,595,delta=2)
                    self.assertAlmostEqual(sheet.rect.height,842,delta=2)
                    page_text = re.sub(r"\s+","",sheet.get_text())
                    self.assertIn(name, page_text)
                    full += page_text
                    self.assertFalse(sheet.get_links())
                self.assertIn(BOOKS[kind][0],full)
                self.assertNotIn("题目标识4",full)
                if kind=="variant":
                    self.assertEqual(full.count("变式标识"),9)
                if kind=="key":
                    self.assertEqual(full.count("变式答案标识"),9)
                if kind=="report":
                    self.assertIn("两周复练安排", full)

    def test_long_text(self):
        import pymupdf
        data=synthetic()
        q=data["questions"][0]
        q["stem"]=("写出解题依据。$x^2+1$"*150)+"题干最终标记"
        data["questions"]=[q]
        with pymupdf.open(stream=export_pdf(data,"original"), filetype="pdf") as file:
            full = re.sub(r"\s+","","".join(sheet.get_text() for sheet in file))
            self.assertIn("题干最终标记",full)
            self.assertIn("续",full)
            self.assertEqual(full.count("写出解题依据"),150)


if __name__ == "__main__":
    unittest.main()

