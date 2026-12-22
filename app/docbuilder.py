# Copyright (c) 2026 Ushasreevalli G. All rights reserved.
# Viewing only. No copying, modification or reuse without written permission. See LICENSE.
"""Builds a clean, plain Word file from the final resume text."""
import io
import re

from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt

from .parser import SECTION_PATTERNS

BULLETS = "\u2022\u25cf\u25aa\u25e6\u00b7*-\u2013"


def _is_heading(line: str) -> bool:
    s = line.strip().rstrip(":")
    if not s or len(s) > 40:
        return False
    low = s.lower()
    if any(re.match(p, low) for p in SECTION_PATTERNS.values()):
        return True
    letters = [c for c in s if c.isalpha()]
    return len(letters) >= 3 and s.upper() == s


def _rule(paragraph):
    pPr = paragraph._p.get_or_add_pPr()
    borders = OxmlElement("w:pBdr")
    bottom = OxmlElement("w:bottom")
    for k, v in (("w:val", "single"), ("w:sz", "6"), ("w:space", "1"), ("w:color", "808080")):
        bottom.set(qn(k), v)
    borders.append(bottom)
    pPr.append(borders)


def build_docx(text: str) -> bytes:
    doc = Document()
    sec = doc.sections[0]
    sec.page_width, sec.page_height = Inches(8.27), Inches(11.69)  # A4
    sec.left_margin = sec.right_margin = Inches(0.8)
    sec.top_margin = sec.bottom_margin = Inches(0.7)
    normal = doc.styles["Normal"]
    normal.font.name = "Calibri"
    normal.font.size = Pt(10.5)

    last = None  # last body paragraph, used to rejoin lines wrapped by the PDF
    first = True
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            last = None
            continue
        if first:
            p = doc.add_paragraph()
            r = p.add_run(line); r.bold = True; r.font.size = Pt(16)
            p.paragraph_format.space_after = Pt(2)
            first = False
            continue
        if _is_heading(line):
            p = doc.add_paragraph()
            r = p.add_run(line.rstrip(":").upper() if line.isupper() else line.rstrip(":"))
            r.bold = True; r.font.size = Pt(11.5)
            p.paragraph_format.space_before = Pt(10)
            p.paragraph_format.space_after = Pt(3)
            _rule(p)
            last = None
            continue
        if line[0] in BULLETS and (len(line) == 1 or line[1] == " " or line[0] in "\u2022\u25cf\u25aa\u25e6\u00b7"):
            p = doc.add_paragraph(line[1:].strip(), style="List Bullet")
            p.paragraph_format.space_after = Pt(1)
            last = p
            continue
        if last is not None and line[0].islower():  # wrapped continuation of the line above
            last.add_run(" " + line)
            continue
        p = doc.add_paragraph(line)
        p.paragraph_format.space_after = Pt(2)
        last = p

    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()
