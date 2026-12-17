r"""Generate the one-page, entirely synthetic marked exam used to try the app.

From the PaperStudy directory on Windows:
    .runtime\Scripts\python.exe -B examples\generate_demo.py
"""

from pathlib import Path
import math
import os

import pymupdf as pdf


OUT = Path(__file__).with_name("示例试卷.pdf")
FONT_ROOT = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"


def build():
    doc = pdf.open()
    page = doc.new_page(width=595, height=842)
    fonts = {}
    for ref, filename in (("body", "Deng.ttf"), ("bold", "Dengb.ttf"), ("pen", "simkai.ttf")):
        source = str(FONT_ROOT / filename)
        fonts[ref] = pdf.Font(fontfile=source)
        page.insert_font(fontname=ref, fontfile=source)

    ink = (0.09, 0.15, 0.21)
    blue = (0.08, 0.22, 0.50)
    red = (0.76, 0.12, 0.15)
    teal = (0.02, 0.36, 0.36)
    rule = (0.76, 0.81, 0.84)

    def text(x, y, content, size=13, face="body", color=ink):
        cursor = x
        for run in content.split("²"):
            if cursor != x:
                text(cursor, y-5, "2", size*.67, face, color)
                cursor += size * .4
            assert all(fonts[face].has_glyph(ord(ch)) for ch in run), run
            page.insert_text((cursor, y), run, fontname=face, fontsize=size, color=color)
            cursor += fonts[face].text_length(run, fontsize=size)
        assert cursor <= 580, content

    def answer(y, line):
        text(74, y, line, 16, "pen", blue)

    def stroke(a, b, color=ink, width=1):
        page.draw_line(a, b, color=color, width=width, lineCap=1)

    def mark(x, y, kind):
        if kind == "ok":
            stroke((x-11,y), (x-4,y+8), red, 2.4)
            stroke((x-4,y+8), (x+14,y-14), red, 2.4)
        else:
            stroke((x-8,y-9), (x+8,y+9), red, 2.3)
            stroke((x+9,y-11), (x-8,y+10), red, 2.3)

    text(39, 39, "八年级上学期    /    数学", 11, "bold", teal)
    text(375, 39, "合成示例  ·  无真实学生信息", 11, "bold", teal)
    text(39, 75, "一元二次方程与三角形综合练习", 21, "bold")
    text(452, 74, "模拟批改卷", 13, "bold", red)
    stroke((39,91), (556,91), teal, 1.4)

    text(40, 121, "1.   解方程   3x(x - 1) = 2(x - 1)。", 14, "bold")
    answer(153, "解    3x(x - 1) - 2(x - 1) = 0")
    answer(181, "      (x - 1)(3x - 2) = 0")
    answer(209, "      所以 x = 1 或 x = 2/3。")
    mark(469, 192, "ok")
    stroke((39,232), (556,232), rule, .8)

    text(40, 262, "2.   用配方法解方程   x² - 6x + 5 = 0。", 14, "bold")
    answer(293, "解    x² - 6x = -5")
    answer(321, "      (x - 3)² = 4")
    answer(349, "      x - 3 = 2")
    answer(377, "      所以 x = 5。")
    stroke((118,354), (188,354), red, 1.2)
    mark(247,365,"wrong")
    text(275, 368, "再查开平方这一步", 14, "pen", red)
    stroke((39,399), (556,399), rule, .8)

    text(40, 428, "3.   如图，P 是 △ABC 的内心，BP、CP 分别平分 ∠ABC 和 ∠ACB。", 14, "bold")
    text(65, 452, "若 ∠BPC = 130°，求 ∠BAC 的度数。", 14, "bold")
    answer(489, "解    ∠PBC + ∠PCB")
    answer(517, "      = 180° - 130° = 50°。")
    answer(551, "      所以 ∠BAC = 50°。")
    mark(296,547,"wrong")
    stroke((168,556), (267,556), red, 1.2)
    text(114,582,"这里得到的是哪两个角的和？", 14, "pen", red)

    h = 105
    w = h * math.tan(math.radians(40))
    r = w * math.tan(math.radians(25))
    a, b, c, p = (444,474), (444-w,579), (444+w,579), (444,579-r)
    for u,v in ((a,b), (a,c), (b,c), (b,p), (c,p)):
        stroke(u,v,ink,1.15)
    page.draw_circle(p, 1.8, color=ink, fill=ink)
    for point, letter, dx, dy in ((a,"A",-5,-6),(b,"B",-13,7),(c,"C",5,7),(p,"P",-4,-6)):
        text(point[0]+dx, point[1]+dy, letter, 13, "bold")
    stroke((39,608), (556,608), rule, .8)

    text(40,638,"4.   某工厂七月份的产值是 200 万元，计划九月份的产值达到 288 元。",14,"bold")
    text(65,662,"若八、九两个月的月增长率相同，求平均每月的增长率。",14,"bold")
    answer(694,"解    设平均每月的增长率为 r。")
    answer(722,"      200(1 + r)² = 288")
    answer(750,"      1 + r = 1.2，所以 r = 20%。")
    text(393,736,"单位一致吗？",16,"pen",red)

    stroke((39,784), (556,784), teal, 1)
    text(39,808,"本页题目、作答与批改均为模拟内容，仅用于体验试卷诊断。",10.5,"body",teal)
    text(496,808,"第 1 页",10.5,"bold",teal)
    doc.set_metadata({"title":"八年级数学综合练习 · 模拟批改卷","subject":"系统试用示例"})
    doc.subset_fonts()
    doc.save(OUT, garbage=4, deflate=True)
    doc.close()


if __name__ == "__main__":
    build()
