# -*- coding: utf-8 -*-
"""Markdown → DOCX 段落级转换（在 venv 内运行，保证 python-docx 可用）。"""
import re
import sys

from docx import Document
from docx.shared import Pt

md_path, docx_path = sys.argv[1], sys.argv[2]
md = open(md_path, encoding="utf-8").read()
doc = Document()
doc.styles["Normal"].font.name = "宋体"
doc.styles["Normal"].font.size = Pt(12)
for line in md.splitlines():
    line = line.rstrip()
    if not line:
        continue
    if line.startswith("# "):
        doc.add_heading(line[2:], level=0)
    elif line.startswith("## "):
        doc.add_heading(line[3:], level=1)
    elif line.startswith("### "):
        doc.add_heading(line[4:], level=2)
    elif line.startswith("> "):
        para = doc.add_paragraph(line[2:])
        para.paragraph_format.left_indent = Pt(24)
    elif re.match(r"^[-*]\s", line):
        doc.add_paragraph(re.sub(r"^[-*]\s", "", line), style="List Bullet")
    else:
        doc.add_paragraph(re.sub(r"\*\*(.+?)\*\*", r"\1", line))
doc.save(docx_path)
print("DOCX_OK")
