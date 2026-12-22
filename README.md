# Resume Analyzer

An AI resume checker that only comments on what is actually in your resume.
Upload a resume, paste a job posting, tick the fixes you want, and download an
updated resume in the same layout as the file you uploaded.

**Built by [Ushasreevalli G](https://github.com/USHASREEVALLI)**

## What makes it different
- Every comment points to a real line. Quotes the AI returns are checked against your resume text, and any that are not there are deleted.
- Rewrites cannot invent numbers. Any figure that is not in your resume is flagged.
- Each job requirement is marked matched, weak or missing, with the exact line as proof.
- You choose the fixes. The updated resume keeps your original PDF or Word design.
- You can see what an applicant tracking system reads from your file.
- Your file is processed in memory and is not stored.

## Tech
FastAPI, PyMuPDF, python-docx, Google Gemini (free tier) or Claude, plain HTML and JavaScript.

## Run locally
```
pip install -r requirements.txt
set GEMINI_API_KEY=your_key        # Mac/Linux: export GEMINI_API_KEY=your_key
set GEMINI_MODEL=gemini-flash-latest
uvicorn app.main:app --reload
```
Open http://127.0.0.1:8000

## License
Copyright (c) 2026 Ushasreevalli G. All rights reserved.
This code is public for viewing only. Copying, modifying or reusing it requires
written permission. See [LICENSE](LICENSE).
