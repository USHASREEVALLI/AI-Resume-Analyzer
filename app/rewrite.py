# Copyright (c) 2026 Ushasreevalli G. All rights reserved.
# Viewing only. No copying, modification or reuse without written permission. See LICENSE.
"""Applies the changes a user picked to the extracted resume text, and checks them."""
import re

from .verify import invented_numbers, norm

PLACEHOLDER = re.compile(r"\[[^\]\n]{1,40}\]")


def _norm_with_map(text: str):
    """Same normalisation as verify.norm, but remembers where each character came from."""
    chars, idx, prev_space = [], [], True
    for i, ch in enumerate(text):
        c = ch.lower()
        if ("a" <= c <= "z") or ("0" <= c <= "9") or c in "%$.":
            chars.append(c); idx.append(i); prev_space = False
        elif not prev_space:
            chars.append(" "); idx.append(i); prev_space = True
    while chars and chars[-1] == " ":
        chars.pop(); idx.pop()
    return "".join(chars), idx


def find_span(text: str, quote: str):
    nq = norm(quote)
    if not nq:
        return None
    nt, idx = _norm_with_map(text)
    pos = nt.find(nq)
    if pos < 0:
        return None
    return idx[pos], idx[pos + len(nq) - 1] + 1


def placeholders(s: str) -> list:
    return PLACEHOLDER.findall(s)


def apply_edits(text: str, edits: list):
    """edits: dicts with start, end, new (+ any extra keys). Returns (revised_text, applied, skipped)."""
    edits = sorted(edits, key=lambda e: e["start"])
    out, applied, skipped = [], [], []
    cursor, length = 0, 0
    for e in edits:
        if e["start"] < cursor:  # overlaps the previous change
            skipped.append({**e, "reason": "Overlaps another change"})
            continue
        before = text[cursor:e["start"]]
        out.append(before); length += len(before)
        new = " ".join(e["new"].split())
        e = {**e, "new": new, "new_start": length, "new_end": length + len(new)}
        out.append(new); length += len(new)
        cursor = e["end"]
        applied.append(e)
    out.append(text[cursor:])
    return "".join(out), applied, skipped


def flags_for(new: str, resume_text: str, user_facts: str, needs: str = "") -> list:
    flags = []
    ph = placeholders(new)
    if ph:
        flags.append("Fill in: " + ", ".join(ph))
    nums = invented_numbers(new, resume_text, user_facts)
    if nums:
        flags.append("Check these numbers, they are not in your resume: " + ", ".join(nums))
    if needs.strip():
        flags.append("Add if you can: " + needs.strip())
    return flags
