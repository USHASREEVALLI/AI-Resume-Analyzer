import hmac
import os
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool

from .analyzer import analyze, provider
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


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


app.mount("/static", StaticFiles(directory=STATIC), name="static")
