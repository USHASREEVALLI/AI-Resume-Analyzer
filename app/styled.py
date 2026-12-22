# Copyright (c) 2026 Ushasreevalli G. All rights reserved.
# Viewing only. No copying, modification or reuse without written permission. See LICENSE.
"""Applies the accepted changes inside the user's ORIGINAL file, so the download keeps their layout.
DOCX: edits the text of the matching paragraph runs. PDF: erases the old text and writes the new text in
the same place using the closest standard font. Nothing is stored; the file lives in memory only."""
import io
import re

from .rewrite import _norm_with_map, find_span
from .verify import norm

PUA = re.compile(r"[\uf000-\uf8ff]")


# ---------------------------------------------------------------- DOCX
def _paragraphs(doc):
    seen = set()

    def from_tables(tables):
        for t in tables:
            for row in t.rows:
                for cell in row.cells:
                    for p in cell.paragraphs:
                        yield p
                    yield from from_tables(cell.tables)

    for p in list(doc.paragraphs) + list(from_tables(doc.tables)):
        if id(p._p) not in seen:
            seen.add(id(p._p))
            yield p


def _replace_in_paragraph(p, start, end, new):
    pos, hits = 0, []
    for r in p.runs:
        t = r.text
        rs, re_ = pos, pos + len(t)
        pos = re_
        if re_ > start and rs < end:
            hits.append((r, max(start, rs) - rs, min(end, re_) - rs))
    if not hits:
        return
    main = max(hits, key=lambda h: h[2] - h[1])[0]  # run that holds most of the old text
    for r, a, b in hits:
        t = r.text
        r.text = (t[:a] + new + t[b:]) if r is main else (t[:a] + t[b:])


def edit_docx(data: bytes, edits: list):
    import docx

    doc = docx.Document(io.BytesIO(data))
    paras = list(_paragraphs(doc))
    failed = []
    for e in edits:
        done = False
        for p in paras:
            text = "".join(r.text for r in p.runs)
            span = find_span(text, e["original"])
            if span:
                _replace_in_paragraph(p, span[0], span[1], e["new"])
                done = True
                break
        if not done:
            failed.append(e["original"])
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue(), failed


# ---------------------------------------------------------------- PDF
def _font_for(span):
    name, flags = span["font"].lower(), span["flags"]
    bold = bool(flags & 16) or any(k in name for k in ("bold", "black", "heavy", "semibold"))
    italic = bool(flags & 2) or any(k in name for k in ("italic", "oblique"))
    mono = bool(flags & 8) or any(k in name for k in ("courier", "mono", "consolas"))
    serif = (bool(flags & 4) or any(k in name for k in ("times", "serif", "georgia", "garamond", "cambria", "palatino", "minion", "charter", "book"))) and "sans" not in name
    fam = "co" if mono else ("ti" if serif else "he")
    table = {"he": ("helv", "hebo", "heit", "hebi"), "ti": ("tiro", "tibo", "tiit", "tibi"), "co": ("cour", "cobo", "coit", "cobi")}[fam]
    return table[(1 if bold else 0) + (2 if italic else 0)]


def _rgb(c):
    return ((c >> 16) & 255) / 255, ((c >> 8) & 255) / 255, (c & 255) / 255


def _wrap(text, font, size, width, pm):
    words, lines, cur = text.split(), [], ""
    for w in words:
        trial = (cur + " " + w).strip()
        if cur and pm.get_text_length(trial, fontname=font, fontsize=size) > width:
            lines.append(cur)
            cur = w
        else:
            cur = trial
    if cur:
        lines.append(cur)
    return lines or [""]


def _page_lines(page):
    out = []
    for b in page.get_text("dict", sort=True)["blocks"]:
        if b.get("type") != 0:
            continue
        for l in b["lines"]:
            spans = [s for s in l["spans"] if s["text"]]
            if spans:
                out.append({"bbox": l["bbox"], "spans": spans})
    return out


def _locate(lines, quote):
    """Find the quote across spans. Returns dict describing the matched spans, or None."""
    text, where = "", []
    for li, l in enumerate(lines):
        for si, s in enumerate(l["spans"]):
            for k, _ch in enumerate(s["text"]):
                where.append((li, si, k))
            text += s["text"]
        where.append((li, -1, -1))
        text += "\n"
    nq = norm(quote)
    if not nq:
        return None
    nt, idx = _norm_with_map(text)
    pos = nt.find(nq)
    if pos < 0:
        return None
    s_pos, e_pos = idx[pos], idx[pos + len(nq) - 1]
    (li0, sj0, off0), (li1, sj1, off1) = where[s_pos], where[e_pos]
    if sj0 < 0 or sj1 < 0:
        return None
    return {"li0": li0, "sj0": sj0, "off0": off0, "li1": li1, "sj1": sj1, "off1": off1}


def edit_pdf(data: bytes, edits: list):
    import pymupdf as pm

    doc = pm.open(stream=data, filetype="pdf")
    pending = list(range(len(edits)))
    for page in doc:
        if not pending:
            break
        lines = _page_lines(page)
        plans, redacts = [], []
        for n in list(pending):
            e = edits[n]
            m = _locate(lines, e["original"])
            if not m:
                continue
            li0, sj0, li1, sj1 = m["li0"], m["sj0"], m["li1"], m["sj1"]
            first_span = lines[li0]["spans"][sj0]
            last_span = lines[li1]["spans"][sj1]
            prefix = PUA.sub("\u2022", first_span["text"][:m["off0"]])
            suffix = last_span["text"][m["off1"] + 1:]
            new_text = (prefix + e["new"] + suffix).strip() if prefix.strip() else prefix + e["new"] + suffix

            # rectangles to erase, and the span (if any) that follows on the last line
            rects, x0 = [], None
            for li in range(li0, li1 + 1):
                sp = lines[li]["spans"]
                a = sj0 if li == li0 else 0
                b = sj1 if li == li1 else len(sp) - 1
                chosen = sp[a:b + 1]
                lx0, lx1 = min(s["bbox"][0] for s in chosen), max(s["bbox"][2] for s in chosen)
                ly0, ly1 = lines[li]["bbox"][1], lines[li]["bbox"][3]
                shrink = (ly1 - ly0) * 0.15
                rects.append(pm.Rect(lx0, ly0 + shrink, lx1, ly1 - shrink))
                x0 = lx0 if x0 is None else min(x0, lx0)
            after = lines[li1]["spans"][sj1 + 1:]
            size = first_span["size"]
            font, color = _font_for(first_span), _rgb(first_span["color"])
            baseline = first_span["origin"][1]
            pitch = (lines[li0 + 1]["bbox"][1] - lines[li0]["bbox"][1]) if li1 > li0 else size * 1.2
            pitch = pitch if 0.8 * size < pitch < 2.2 * size else size * 1.2
            ratio = pitch / size

            # width: up to the next span on the line, or the right edge of lines in the same column
            left_margin = max(18.0, min(l["bbox"][0] for l in lines))
            right = page.rect.width - left_margin
            band_top, band_bot = min(r.y0 for r in rects), max(r.y1 for r in rects)
            matched_right = max(r.x1 for r in rects)
            for l in lines:  # anything to the right on the same rows (a date, another column) limits the width
                if l["bbox"][1] < band_bot and l["bbox"][3] > band_top and l["bbox"][0] > matched_right - 1:
                    right = min(right, l["bbox"][0] - 6)
            if after:
                right = min(right, after[0]["bbox"][0] - 4)
            right = max(right, matched_right)
            width = max(30, right - x0)

            # room below: next line that overlaps this column
            orig_bottom = lines[li1]["bbox"][3]
            below = [l["bbox"][1] for l in lines if l["bbox"][1] >= orig_bottom - 0.5 and l["bbox"][2] > x0 and l["bbox"][0] < right]
            limit = (min(below) - 1.0) if below else page.rect.height - 24
            room_bottom = orig_bottom + 0.7 * max(0, limit - orig_bottom)

            placed = None
            fs = size
            while fs >= size * 0.82:
                wrapped = _wrap(new_text, font, fs, width, pm)
                need_bottom = baseline + (len(wrapped) - 1) * ratio * fs + fs * 0.3
                if need_bottom <= max(orig_bottom + 0.5, room_bottom):
                    placed = (wrapped, fs)
                    break
                fs -= 0.25
            if not placed:
                continue
            plans.append({"x0": x0, "baseline": baseline, "pitch": ratio * placed[1], "font": font, "color": color, "lines": placed[0], "size": placed[1]})
            redacts += rects
            pending.remove(n)
        for r in redacts:
            page.add_redact_annot(r, fill=False)
        if redacts:
            try:
                page.apply_redactions(images=0, graphics=0)
            except TypeError:
                page.apply_redactions()
        for pl in plans:
            for k, ln in enumerate(pl["lines"]):
                page.insert_text(pm.Point(pl["x0"], pl["baseline"] + k * pl["pitch"]), ln,
                                 fontname=pl["font"], fontsize=pl["size"], color=pl["color"])
    out = doc.tobytes(garbage=3, deflate=True)
    return out, [edits[n]["original"] for n in pending]
