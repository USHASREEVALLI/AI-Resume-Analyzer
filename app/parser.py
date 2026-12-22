# Copyright (c) 2026 Ushasreevalli G. All rights reserved.
# Viewing only. No copying, modification or reuse without written permission. See LICENSE.
"""Resume parsing + ATS-style readability checks. Works fully in memory (nothing is written to disk)."""
import io
import re

SECTION_PATTERNS = {
    "experience": r"^(work |professional )?(experience|employment|internships?)\b",
    "education": r"^education\b",
    "skills": r"^(technical )?skills\b",
    "projects": r"^(academic |personal )?projects?\b",
    "summary": r"^(summary|profile|objective|about)\b",
    "certifications": r"^(certifications?|courses|achievements|awards)\b",
}


def _pdf(data: bytes):
    import pymupdf as fitz  # PyMuPDF

    doc = fitz.open(stream=data, filetype="pdf")
    pages, warnings, multi_col = [], [], 0
    for page in doc:
        pages.append(page.get_text("text", sort=True))
        blocks = [b for b in page.get_text("blocks") if b[6] == 0]
        if len(blocks) >= 6:
            w = page.rect.width
            left = sum(1 for b in blocks if b[0] < w * 0.2)
            right = sum(1 for b in blocks if b[0] > w * 0.4)
            if left / len(blocks) > 0.3 and right / len(blocks) > 0.3:
                multi_col += 1
    if multi_col:
        warnings.append("Looks like a multi-column layout. Many ATS parsers read columns out of order.")
    text = "\n".join(pages)
    if len(text.strip()) < 100:
        warnings.append("Almost no text could be extracted. The PDF may be a scanned image, which an ATS cannot read.")
    return text, len(doc), warnings


def _docx(data: bytes):
    import docx

    d = docx.Document(io.BytesIO(data))
    parts = [p.text for p in d.paragraphs]
    warnings = []
    if d.tables:
        warnings.append("Resume uses tables. Some ATS parsers skip or scramble table content.")
        for t in d.tables:
            for row in t.rows:
                parts.append(" | ".join(c.text.strip() for c in row.cells))
    return "\n".join(parts), 1, warnings


def extract_text(filename: str, data: bytes) -> dict:
    name = filename.lower()
    if name.endswith(".pdf"):
        text, pages, warnings = _pdf(data)
    elif name.endswith(".docx"):
        text, pages, warnings = _docx(data)
    elif name.endswith(".txt"):
        text, pages, warnings = data.decode("utf-8", errors="ignore"), 1, []
    else:
        raise ValueError("Unsupported file type. Upload a PDF, DOCX or TXT file.")

    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    warnings += ats_checks(text, pages)
    return {"text": text, "pages": pages, "warnings": warnings, "sections": detect_sections(text)}


def detect_sections(text: str) -> list:
    found = set()
    for line in text.splitlines():
        s = line.strip().lower().rstrip(":")
        if 0 < len(s) < 40:
            for name, pat in SECTION_PATTERNS.items():
                if re.match(pat, s):
                    found.add(name)
    return sorted(found)


def ats_checks(text: str, pages: int) -> list:
    w = []
    if not re.search(r"[\w.+-]+@[\w-]+\.[\w.]+", text):
        w.append("No email address found in the extracted text.")
    if not re.search(r"(\+?\d[\d\s\-()]{8,}\d)", text):
        w.append("No phone number found in the extracted text.")
    secs = detect_sections(text)
    for needed in ("experience", "education", "skills"):
        if needed not in secs and not (needed == "experience" and "projects" in secs):
            w.append(f"No clear '{needed.title()}' heading detected. ATS systems rely on standard headings.")
    if pages > 2:
        w.append(f"Resume is {pages} pages. Most recruiters expect 1 page (fresher) or 2 pages.")
    if re.search(r"[\u2022\u25cf\u25aa\uf0b7]\s*\n", text):
        w.append("Bullet characters sit on their own lines, which suggests a broken text order.")
    return w
