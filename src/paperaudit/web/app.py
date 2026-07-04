"""FastAPI front-end: upload a PDF, get a screening report in the browser.

Design notes:
  * The heavy lifting is the exact same `audit()` pipeline the CLI uses — this
    module only handles HTTP, file I/O, and shaping the JSON the page renders.
  * The AI panel is opt-in per request: a visitor may paste THEIR OWN provider
    key, which is used only for that one request and never stored or logged.
    With no key the deterministic detectors still run (and are free).
  * The endpoint is a sync `def`, so FastAPI runs it in a worker thread and the
    (CPU/network-bound) audit doesn't block the event loop.

Run locally:  uvicorn paperaudit.web.app:app --reload
"""

from __future__ import annotations

import os
import pathlib
import tempfile

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse

from .. import __version__
from ..chain import build_attestation, prepared_call
from ..pipeline import audit

MAX_BYTES = 25 * 1024 * 1024  # 25 MB upload cap
STATIC = pathlib.Path(__file__).parent / "static"

app = FastAPI(title="PaperAudit", version=__version__)


@app.get("/", response_class=HTMLResponse)
def index() -> str:
    return (STATIC / "index.html").read_text(encoding="utf-8")


@app.get("/healthz")
def healthz() -> dict:
    return {"ok": True, "version": __version__}


@app.post("/api/audit")
def api_audit(
    pdf: UploadFile = File(...),
    offline: bool = Form(False),
    use_llm: bool = Form(False),
    provider: str = Form(""),
    model: str = Form(""),
    api_key: str = Form(""),
    max_refs: int = Form(25),
    publish_chain: bool = Form(False),
    doi: str = Form(""),
) -> JSONResponse:
    if not (pdf.filename or "").lower().endswith(".pdf"):
        raise HTTPException(400, "please upload a .pdf file")
    data = pdf.file.read()
    if not data:
        raise HTTPException(400, "empty upload")
    if len(data) > MAX_BYTES:
        raise HTTPException(413, "file too large (max 25 MB)")

    tmp = tempfile.NamedTemporaryFile(suffix=".pdf", delete=False)
    try:
        tmp.write(data)
        tmp.close()
        report = audit(
            tmp.name,
            use_llm=use_llm,
            offline=offline,
            max_refs=max(1, min(int(max_refs), 60)),
            provider=(provider or None),
            model=(model or None),
            api_key=(api_key or None),
        )
        # Never expose the server's temp path; show the uploaded filename instead.
        report.paper_path = pdf.filename or "uploaded.pdf"
        out = report.to_dict()
        out["counts"] = report.counts()

        if publish_chain:
            att = build_attestation(report, pdf_path=tmp.name, doi=(doi or None))
            if att is not None:
                out["attestation"] = {**att, "prepared_call": prepared_call(att)}
        return JSONResponse(out)
    finally:
        api_key = ""  # do not retain the visitor's key beyond this request
        try:
            os.unlink(tmp.name)
        except OSError:
            pass
