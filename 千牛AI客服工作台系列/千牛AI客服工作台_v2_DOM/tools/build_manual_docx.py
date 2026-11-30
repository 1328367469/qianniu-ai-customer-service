from pathlib import Path
import re
from docx import Document
from docx.shared import Pt, Cm, RGBColor
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.enum.table import WD_TABLE_ALIGNMENT, WD_CELL_VERTICAL_ALIGNMENT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn

ROOT = Path(__file__).parents[1]
MD = ROOT / "千牛AI客服工作台使用与交付手册.md"
OUTDIR = ROOT / "交付资料"
OUT = OUTDIR / "千牛AI客服工作台使用与交付手册.docx"

def shade(cell, fill):
    tcPr = cell._tc.get_or_add_tcPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:fill"), fill)
    tcPr.append(shd)

def set_cell_text(cell, text, bold=False, color=None):
    cell.text = ""
    p = cell.paragraphs[0]
    p.paragraph_format.space_after = Pt(2)
    r = p.add_run(text)
    r.bold = bold
    r.font.size = Pt(9)
    if color:
        r.font.color.rgb = RGBColor.from_string(color)
    cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER

def add_table(doc, lines):
    rows = [[x.strip() for x in line.strip().strip("|").split("|")] for line in lines]
    if len(rows) < 2:
        return
    table = doc.add_table(rows=1, cols=len(rows[0]))
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    table.style = "Table Grid"
    for j, val in enumerate(rows[0]):
        set_cell_text(table.rows[0].cells[j], val, bold=True, color="FFFFFF")
        shade(table.rows[0].cells[j], "1F4E78")
    for row in rows[2:]:
        cells = table.add_row().cells
        for j in range(len(rows[0])):
            set_cell_text(cells[j], row[j] if j < len(row) else "")
            if len(table.rows) % 2 == 0:
                shade(cells[j], "F2F6FA")
    doc.add_paragraph().paragraph_format.space_after = Pt(2)

def build():
    OUTDIR.mkdir(parents=True, exist_ok=True)
    doc = Document()
    sec = doc.sections[0]
    sec.top_margin = Cm(1.8); sec.bottom_margin = Cm(1.7)
    sec.left_margin = Cm(2.0); sec.right_margin = Cm(2.0)
    styles = doc.styles
    styles["Normal"].font.name = "Microsoft YaHei"
    styles["Normal"]._element.rPr.rFonts.set(qn("w:eastAsia"), "Microsoft YaHei")
    styles["Normal"].font.size = Pt(10.5)
    for name, size in (("Title", 22), ("Heading 1", 16), ("Heading 2", 12.5), ("Heading 3", 11)):
        styles[name].font.name = "Microsoft YaHei"
        styles[name]._element.rPr.rFonts.set(qn("w:eastAsia"), "Microsoft YaHei")
        styles[name].font.size = Pt(size)
        styles[name].font.color.rgb = RGBColor(0, 0, 0)
    header = sec.header.paragraphs[0]
    header.text = "千牛 AI 客服工作台 | 客户交付手册"
    header.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    header.runs[0].font.size = Pt(8); header.runs[0].font.color.rgb = RGBColor(100,100,100)
    footer = sec.footer.paragraphs[0]
    footer.text = "请以当前 EXE 和 data 配置为准"
    footer.alignment = WD_ALIGN_PARAGRAPH.CENTER
    footer.runs[0].font.size = Pt(8); footer.runs[0].font.color.rgb = RGBColor(100,100,100)

    lines = MD.read_text(encoding="utf-8-sig").splitlines()
    i = 0
    while i < len(lines):
        line = lines[i].rstrip()
        if not line:
            i += 1; continue
        if line.startswith("# "):
            p = doc.add_paragraph(style="Title"); p.add_run(line[2:].strip()); p.alignment = WD_ALIGN_PARAGRAPH.LEFT
        elif line.startswith("## "):
            doc.add_heading(line[3:].strip(), level=1)
        elif line.startswith("### "):
            doc.add_heading(line[4:].strip(), level=2)
        elif line.startswith("| ") or line.startswith("|---"):
            block=[]
            while i < len(lines) and (lines[i].startswith("|") or not lines[i].strip()):
                if lines[i].startswith("|"): block.append(lines[i])
                i += 1
            add_table(doc, block); continue
        elif line.startswith("```"):
            code=[]; i += 1
            while i < len(lines) and not lines[i].startswith("```"):
                code.append(lines[i]); i += 1
            p=doc.add_paragraph(); p.paragraph_format.left_indent=Cm(0.5); p.paragraph_format.space_after=Pt(6)
            r=p.add_run("\n".join(code)); r.font.name="Consolas"; r.font.size=Pt(8.5)
        elif line.startswith("- "):
            p=doc.add_paragraph(style="List Bullet"); p.add_run(line[2:].strip())
        elif re.match(r"^\d+\. ", line):
            p=doc.add_paragraph(style="List Number"); p.add_run(re.sub(r"^\d+\. ", "", line))
        else:
            p=doc.add_paragraph(line)
            p.paragraph_format.space_after=Pt(5)
        i += 1
    doc.save(OUT)
    print(OUT)

if __name__ == "__main__":
    build()
