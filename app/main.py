# Copyright (c) 2026 Ushasreevalli G. All rights reserved.
# Viewing only. No copying, modification or reuse without written permission. See LICENSE.
import base64
import hmac
import os
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool

from .analyzer import analyze, apply_changes, provider
from .docbuilder import build_docx
from .styled import edit_docx, edit_pdf
from .rewrite import apply_edits, find_span, flags_for, placeholders
from .verify import norm
from .limits import limiter
from .parser import extract_text

app = FastAPI(title="Resume Analyzer")
STATIC = Path(__file__).parent / "static"
MAX_BYTES = 5 * 1024 * 1024
ACCESS_CODE = os.environ.get("ACCESS_CODE", "")  # set this to keep the site friends-only


def client_ip(request: Request) -> str:
    fwd = request.headers.get("x-forwarded-for")
    if fwd:
        return fwd.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


@app.get("/api/config")
def config():
    return {"access_code_required": bool(ACCESS_CODE), "daily_limit": limiter.per_ip}


@app.post("/api/analyze")
async def analyze_resume(
    request: Request,
    file: UploadFile = File(...),
    job_description: str = Form(""),
    mode: str = Form("student"),
    access_code: str = Form(""),
):
    if ACCESS_CODE and not hmac.compare_digest(access_code.strip().encode(), ACCESS_CODE.encode()):
        raise HTTPException(401, "Wrong or missing access code.")
    data = await file.read()  # held in memory only, never saved
    if len(data) > MAX_BYTES:
        raise HTTPException(413, "File is larger than 5 MB.")
    try:
        parsed = extract_text(file.filename or "", data)
    except ValueError as e:
        raise HTTPException(400, str(e))
    except Exception:
        raise HTTPException(400, "Could not read this file. Try exporting it as a fresh PDF.")
    if len(parsed["text"]) < 50:
        raise HTTPException(422, "No readable text found in this file. If it is a scanned image, export a text-based PDF.")
    if not provider():
        raise HTTPException(500, "Server is missing its API key.")

    ip = client_ip(request)
    ok, msg, remaining = limiter.reserve(ip)
    if not ok:
        raise HTTPException(429, msg)
    try:
        report = await run_in_threadpool(analyze, parsed["text"], job_description, mode)
    except Exception as e:
        limiter.refund(ip)  # failed runs do not count against the visitor
        raise HTTPException(502, f"Analysis failed: {e}")
    report["parser"] = {k: parsed[k] for k in ("pages", "warnings", "sections")}
    report["parser"]["extracted_text"] = parsed["text"]
    report["usage"] = {"remaining": remaining}
    return report


class Selection(BaseModel):
    type: str  # "fix" or "rewrite"
    original: str = Field(max_length=2000)
    instructions: list[str] = []  # for "fix": the fixes the user ticked
    text: str = Field("", max_length=2000)  # for "rewrite": the option the user ticked


class GenerateRequest(BaseModel):
    selections: list[Selection] = Field(max_length=40)
    user_facts: str = Field("", max_length=3000)
    access_code: str = ""


def _check_code(code: str):
    if ACCESS_CODE and not hmac.compare_digest(code.strip().encode(), ACCESS_CODE.encode()):
        raise HTTPException(401, "Wrong or missing access code.")


@app.post("/api/generate")
async def generate(request: Request, file: UploadFile = File(...), payload: str = Form(...)):
    try:
        req = GenerateRequest.model_validate_json(payload)
    except Exception:
        raise HTTPException(400, "Could not read your selections. Please try again.")
    _check_code(req.access_code)
    if not req.selections:
        raise HTTPException(400, "Tick at least one change first.")
    if not provider():
        raise HTTPException(500, "Server is missing its API key.")
    data = await file.read()  # the original file, kept in memory only
    if len(data) > MAX_BYTES:
        raise HTTPException(413, "File is larger than 5 MB.")
    filename = file.filename or ""
    try:
        parsed = extract_text(filename, data)
    except Exception:
        raise HTTPException(400, "Could not read your resume file again. Please upload it and analyze once more.")
    resume_text = parsed["text"]

    # one change per line; a rewrite option beats tick-boxed fixes on the same line
    chosen = {}
    for sel in req.selections:
        key = norm(sel.original)
        if not key:
            continue
        if sel.type == "rewrite" and sel.text.strip():
            chosen[key] = sel
        elif sel.type == "fix" and sel.instructions and key not in chosen:
            chosen[key] = sel

    skipped, plan = [], []
    for sel in chosen.values():
        span = find_span(resume_text, sel.original)
        if not span:
            skipped.append({"original": sel.original, "reason": "Could not find this line in your resume text"})
            continue
        plan.append({"sel": sel, "start": span[0], "end": span[1]})

    ai_items, direct = [], []
    for n, item in enumerate(plan):
        sel = item["sel"]
        if sel.type == "fix":
            ai_items.append({"index": n, "line": sel.original, "instructions": sel.instructions[:5]})
        elif req.user_facts.strip() and placeholders(sel.text):
            ai_items.append({"index": n, "line": sel.text,
                             "instructions": ["Fill the [bracket placeholders] using USER FACTS where possible. Change nothing else."]})
        else:
            direct.append(n)

    ip = client_ip(request)
    ok, msg, remaining = limiter.reserve(ip, "generate")
    if not ok:
        raise HTTPException(429, msg)
    try:
        ai = await run_in_threadpool(apply_changes, resume_text, ai_items, req.user_facts) if ai_items else {}
    except Exception as e:
        limiter.refund(ip, "generate")
        raise HTTPException(502, f"Could not build the resume: {e}")

    edits = []
    for n, item in enumerate(plan):
        sel = item["sel"]
        needs = ""
        if n in direct:
            new = sel.text.strip()
        elif n in ai:
            new, needs = ai[n]["revised"], ai[n]["needs"]
        else:
            skipped.append({"original": sel.original, "reason": "The AI did not return a new version of this line"})
            continue
        edits.append({"start": item["start"], "end": item["end"], "new": new, "original": sel.original,
                      "kind": sel.type, "needs": needs,
                      "flags": flags_for(new, resume_text, req.user_facts, needs)})
    revised, applied, overlap = apply_edits(resume_text, edits)
    skipped += [{"original": e["original"], "reason": e["reason"]} for e in overlap]
    changes = [{k: e[k] for k in ("original", "new", "kind", "flags", "new_start", "new_end")} for e in applied]
    styled = None
    name = filename.lower()
    if applied and (name.endswith(".pdf") or name.endswith(".docx")):
        pairs = [{"original": e["original"], "new": e["new"]} for e in applied]
        try:
            if name.endswith(".pdf"):
                out, failed = await run_in_threadpool(edit_pdf, data, pairs)
                ext, mime = "pdf", "application/pdf"
            else:
                out, failed = await run_in_threadpool(edit_docx, data, pairs)
                ext, mime = "docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
            styled = {"ext": ext, "mime": mime, "b64": base64.b64encode(out).decode(), "failed": failed}
        except Exception:
            styled = None  # fall back to the plain Word file below
    plain = base64.b64encode(await run_in_threadpool(build_docx, revised)).decode()
    return {"revised_text": revised, "changes": changes, "skipped": skipped, "styled": styled,
            "plain_docx_b64": plain, "usage": {"remaining": remaining}}


class DocxRequest(BaseModel):
    text: str = Field(max_length=30000)
    access_code: str = ""


@app.post("/api/docx")
def make_docx(req: DocxRequest):
    _check_code(req.access_code)
    data = build_docx(req.text)
    return Response(data, media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                    headers={"Content-Disposition": 'attachment; filename="Updated-Resume.docx"'})


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


app.mount("/static", StaticFiles(directory=STATIC), name="static")
