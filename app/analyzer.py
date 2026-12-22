# Copyright (c) 2026 Ushasreevalli G. All rights reserved.
# Viewing only. No copying, modification or reuse without written permission. See LICENSE.
"""Resume analysis. Uses Gemini (free tier) if GEMINI_API_KEY is set, otherwise Claude if ANTHROPIC_API_KEY is set."""
import json
import os
import re

from .verify import verify_result

# Models are tried in order. If one is missing or rate-limited, the next is used.
GEMINI_MODELS = [m.strip() for m in os.environ.get(
    "GEMINI_MODEL", "gemini-3.5-flash,gemini-3.5-flash-lite,gemini-3.1-flash-lite").split(",") if m.strip()]
CLAUDE_MODEL = os.environ.get("ANALYZER_MODEL", "claude-sonnet-5-5")

MODES = {
    "student": "The candidate is a student or fresher. Weigh projects, coursework, internships, leadership and skills. Do not penalise missing full-time experience.",
    "experienced": "The candidate is an experienced professional. Weigh scope, ownership, measurable outcomes and career progression.",
    "switcher": "The candidate is switching careers. Weigh transferable skills and how well past work is framed for the new target role.",
}
RUBRIC_KEYS = ["relevance", "impact", "clarity", "structure", "ats_readability"]

SYSTEM = """You are a rigorous resume reviewer. Follow these rules strictly:
1. EVIDENCE: Every quote you return must be copied VERBATIM from the resume text. Never paraphrase inside a quote field.
2. NO FABRICATION: Never invent metrics, tools, employers, dates or skills. In rewrites, use only facts present in the resume. If a bullet needs a number or detail you do not have, put a question for the candidate in `questions` and use a clear placeholder like [X%] in the rewrite.
3. SPECIFIC: Each piece of line feedback must point to one exact line and say what is wrong and how to fix it. No generic advice.
4. HONEST SCORING: Scores are 0-10 integers. Give a short reason for each. Do not inflate.
5. If a job description is provided, extract its concrete requirements (max 12, most important first) and judge each against the resume: matched (clear evidence), weak (indirect or thin evidence), missing (none).
6. If no job description is given, return an empty requirements list and judge relevance against the candidate's apparent target role.
Return ONLY a JSON object, no markdown, in exactly this shape:
{
 "summary": "2-3 sentence honest assessment",
 "requirements": [{"requirement": "", "importance": "must|nice", "status": "matched|weak|missing", "evidence": "verbatim resume line or empty string", "note": "one sentence"}],
 "rubric": {"relevance": {"score": 0, "reason": ""}, "impact": {"score": 0, "reason": ""}, "clarity": {"score": 0, "reason": ""}, "structure": {"score": 0, "reason": ""}, "ats_readability": {"score": 0, "reason": ""}},
 "line_feedback": [{"quote": "verbatim resume line", "issue": "", "fixes": ["first way to fix it", "second, different way to fix it"]}],
 "rewrites": [{"original": "verbatim resume line", "options": [{"label": "short name of the angle, e.g. Impact-first", "text": "rewritten line"}], "questions": [""]}]
}
Give 6-10 line_feedback items ordered by impact, each with 2-3 genuinely different ways to fix it in `fixes` (short, actionable, no invented facts) and up to 5 rewrites of the weakest bullets. Each rewrite must have 2-3 genuinely different options (for example impact-first, skills-first, concise), each using only facts from the resume, so the candidate can pick the one that fits."""


def _user_prompt(resume_text, job_description, mode):
    jd = job_description.strip() or "(none provided)"
    return (f"CANDIDATE TYPE: {MODES.get(mode, MODES['student'])}\n\n"
            f"JOB DESCRIPTION:\n{jd[:8000]}\n\nRESUME TEXT:\n{resume_text[:15000]}")


def parse_json(text: str) -> dict:
    text = text.strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text)
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        start, end = text.find("{"), text.rfind("}")
        if start != -1 and end > start:
            return json.loads(text[start:end + 1])
        raise


def normalize(r: dict) -> dict:
    """Make sure the UI always gets the fields it expects, whatever the model returned."""
    r = r if isinstance(r, dict) else {}
    r.setdefault("summary", "")
    r["requirements"] = [x for x in r.get("requirements") or [] if isinstance(x, dict)]
    for x in r["requirements"]:
        x.setdefault("requirement", ""); x.setdefault("note", ""); x["evidence"] = x.get("evidence") or ""
        x["importance"] = x.get("importance") if x.get("importance") in ("must", "nice") else "nice"
        x["status"] = x.get("status") if x.get("status") in ("matched", "weak", "missing") else "weak"
    rub = r.get("rubric") if isinstance(r.get("rubric"), dict) else {}
    r["rubric"] = {}
    for k in RUBRIC_KEYS:
        item = rub.get(k) if isinstance(rub.get(k), dict) else {}
        try:
            score = max(0, min(10, int(round(float(item.get("score", 0))))))
        except (TypeError, ValueError):
            score = 0
        r["rubric"][k] = {"score": score, "reason": str(item.get("reason", ""))}
    r["line_feedback"] = [x for x in r.get("line_feedback") or [] if isinstance(x, dict)]
    r["rewrites"] = [x for x in r.get("rewrites") or [] if isinstance(x, dict)]
    for x in r["line_feedback"]:
        x.setdefault("quote", ""); x.setdefault("issue", "")
        fixes = [str(f) for f in (x.get("fixes") or []) if str(f).strip()]
        if not fixes and str(x.get("fix", "")).strip():  # older single-fix shape
            fixes = [str(x["fix"])]
        x["fixes"] = fixes[:3]
    for x in r["rewrites"]:
        x.setdefault("original", "")
        opts = [o for o in x.get("options") or [] if isinstance(o, dict) and str(o.get("text", "")).strip()]
        if not opts and str(x.get("rewritten", "")).strip():  # older single-rewrite shape
            opts = [{"label": "Suggested", "text": x["rewritten"]}]
        x["options"] = [{"label": str(o.get("label") or f"Option {i+1}"), "text": str(o["text"])} for i, o in enumerate(opts[:3])]
        x["questions"] = [q for q in x.get("questions") or [] if isinstance(q, str) and q.strip()]
    return r


def _discover_models(client) -> list:
    """Ask the API which Gemini models this key can actually use."""
    skip = ("image", "tts", "audio", "live", "embed", "robotics", "computer", "veo", "imagen")
    found = []
    try:
        for m in client.models.list():
            name = (getattr(m, "name", "") or "").replace("models/", "")
            actions = getattr(m, "supported_actions", None) or []
            if "flash" in name and "generateContent" in actions and not any(x in name for x in skip):
                found.append(name)
    except Exception:
        pass
    found.sort(key=lambda n: ("lite" in n, "preview" in n, n))
    return found[:4]


def _gemini(user: str, system: str = None) -> dict:
    from google import genai
    from google.genai import types

    client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
    config = types.GenerateContentConfig(
        system_instruction=system or SYSTEM,
        response_mime_type="application/json",
        temperature=0.2,
        max_output_tokens=8000,
    )
    retryable = ("404", "NOT_FOUND", "429", "RESOURCE_EXHAUSTED", "503", "UNAVAILABLE")
    tried, last = [], None

    def attempt(models):
        nonlocal last
        for model in models:
            if model in tried:
                continue
            tried.append(model)
            try:
                resp = client.models.generate_content(model=model, contents=user, config=config)
                return parse_json(resp.text or "")
            except json.JSONDecodeError:
                last = RuntimeError("The model returned malformed JSON. Please try again.")
            except Exception as e:
                last = e
                if not any(c in str(e) for c in retryable):
                    raise
        return None

    out = attempt(GEMINI_MODELS)
    if out is None and last is not None and ("404" in str(last) or "NOT_FOUND" in str(last)):
        out = attempt(_discover_models(client))  # configured names don't exist: use what the key can see
    if out is not None:
        return out
    detail = f"{type(last).__name__}: {str(last)[:300]}"
    if "429" in str(last) or "RESOURCE_EXHAUSTED" in str(last):
        raise RuntimeError("Free-tier limit reached. Wait a minute and retry, or try again tomorrow. (" + detail + ")")
    raise RuntimeError(f"Gemini call failed. Tried models: {', '.join(tried)}. {detail}")


def _claude(user: str, system: str = None) -> dict:
    import anthropic

    client = anthropic.Anthropic()
    resp = client.messages.create(model=CLAUDE_MODEL, max_tokens=4000, system=system or SYSTEM,
                                  messages=[{"role": "user", "content": user}])
    return parse_json("".join(b.text for b in resp.content if b.type == "text"))


def provider() -> str | None:
    if os.environ.get("GEMINI_API_KEY"):
        return "gemini"
    if os.environ.get("ANTHROPIC_API_KEY"):
        return "claude"
    return None


def analyze(resume_text: str, job_description: str, mode: str) -> dict:
    user = _user_prompt(resume_text, job_description, mode)
    raw = _gemini(user) if provider() == "gemini" else _claude(user)
    return verify_result(normalize(raw), resume_text)


SYSTEM_APPLY = """You edit single lines of a resume. Rules:
1. Use ONLY facts found in the RESUME TEXT or in USER FACTS. Never invent employers, tools, dates, results or numbers.
2. Make the smallest change that satisfies the instructions. Keep the candidate's voice: no first-person pronouns, past tense for finished work.
3. Return each line as ONE line of plain text, no bullet symbol and no line breaks.
4. If an instruction needs a fact you do not have, still improve what you can WITHOUT it, and say what is missing in `needs` (a short phrase). Do not add bracket placeholders.
5. If an item asks you to fill existing [bracket placeholders], fill them only when USER FACTS gives the value; otherwise leave that placeholder exactly as it is.
Return ONLY JSON, no markdown: {"items": [{"index": 0, "revised": "the new line", "needs": ""}]}"""


def apply_changes(resume_text: str, items: list, user_facts: str) -> dict:
    """items: [{"index": int, "line": str, "instructions": [str]}] -> {index: {"revised": str, "needs": str}}"""
    user = (f"RESUME TEXT (for facts only):\n{resume_text[:15000]}\n\n"
            f"USER FACTS:\n{user_facts.strip()[:3000] or '(none)'}\n\n"
            f"ITEMS:\n{json.dumps(items, ensure_ascii=False)}")
    raw = _gemini(user, SYSTEM_APPLY) if provider() == "gemini" else _claude(user, SYSTEM_APPLY)
    out = {}
    for it in (raw.get("items") if isinstance(raw, dict) else None) or []:
        if isinstance(it, dict) and isinstance(it.get("index"), int) and str(it.get("revised", "")).strip():
            out[it["index"]] = {"revised": str(it["revised"]).strip(), "needs": str(it.get("needs") or "")}
    return out
