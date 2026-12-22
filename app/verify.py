# Copyright (c) 2026 Ushasreevalli G. All rights reserved.
# Viewing only. No copying, modification or reuse without written permission. See LICENSE.
"""Anti-hallucination checks: every quote must exist in the resume, and rewrites may not add new numbers."""
import re
from difflib import SequenceMatcher


def norm(s: str) -> str:
    return re.sub(r"[^a-z0-9%$.]+", " ", s.lower()).strip()


def quote_in_text(quote: str, text: str, threshold: float = 0.9) -> bool:
    q, t = norm(quote), norm(text)
    if not q:
        return False
    if q in t:
        return True
    m = SequenceMatcher(None, q, t, autojunk=False).find_longest_match(0, len(q), 0, len(t))
    return m.size / len(q) >= threshold


_NUM = re.compile(r"\d+(?:[.,]\d+)?\s?(?:%|k|K|x|\+)?")


def numbers(s: str) -> set:
    return {re.sub(r"[\s,]", "", n).lower() for n in _NUM.findall(s)}


def invented_numbers(rewrite: str, resume_text: str, user_context: str = "") -> list:
    allowed = numbers(resume_text) | numbers(user_context)
    return sorted(numbers(rewrite) - allowed)


def verify_result(result: dict, resume_text: str) -> dict:
    for req in result.get("requirements", []):
        ev = req.get("evidence", "")
        req["evidence_verified"] = bool(ev) and quote_in_text(ev, resume_text)
        if ev and not req["evidence_verified"]:
            req["evidence"] = ""
            if req.get("status") == "matched":
                req["status"] = "weak"
            req["note"] = (req.get("note", "") + " (Quoted evidence could not be found in the resume, so it was removed.)").strip()
    for fb in result.get("line_feedback", []):
        fb["quote_verified"] = quote_in_text(fb.get("quote", ""), resume_text)
    result["line_feedback"] = [f for f in result.get("line_feedback", []) if f["quote_verified"]]
    for rw in result.get("rewrites", []):
        rw["original_verified"] = quote_in_text(rw.get("original", ""), resume_text)
        for opt in rw.get("options", []):
            opt["invented_numbers"] = invented_numbers(opt.get("text", ""), resume_text)
    result["rewrites"] = [r for r in result.get("rewrites", []) if r["original_verified"] and r.get("options")]
    return result
