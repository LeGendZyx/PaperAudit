"""The three specialist reviewer agents.

Each agent gets the relevant slice of the paper plus the deterministic scan's
results, investigates with tools (the same deterministic detectors, exposed as
callable tools), and hands back structured findings. LLM judgement is used for
extraction and interpretation — never for arithmetic.
"""

from __future__ import annotations

import base64
import io
import json
import urllib.parse
from typing import Any

import anthropic
import httpx

from ..detectors import grim, pvalues, references
from ..ingest.pdf import PaperContent, PaperImage
from ..report.model import Evidence, Finding
from .client import run_specialist

MAX_TEXT_CHARS = 60_000
_SHARED_RULES = """
You are one reviewer on PaperAudit, an open-source research-integrity screening panel.

Non-negotiable rules:
- You flag ANOMALIES that need human review. You never accuse anyone of fraud,
  and you never state that misconduct occurred. Wording: "inconsistent with",
  "cannot be produced by", "requires verification".
- Every finding must be anchored to concrete evidence: a page number, a verbatim
  quote, and/or a tool computation. No vibes-based findings.
- Use the deterministic tools for all arithmetic. Do not compute p-values or
  check means in your head.
- Do not re-report findings the deterministic scan already made (they are shown
  to you). Add findings the scan missed, or add interpretation the scan cannot make.
- If you find nothing new, submit an empty findings list with a short summary.
  A clean report is a valid and useful result.
- Calibrate severity: "high" only for anomalies that, if real, would undermine
  the paper's conclusions.
"""


def _clip(text: str, limit: int = MAX_TEXT_CHARS) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n\n[... truncated, {len(text) - limit} characters omitted ...]"


def _to_findings(payload: dict | None, detector: str, category: str) -> list[Finding]:
    out: list[Finding] = []
    if not payload:
        return out
    for f in payload.get("findings", []):
        try:
            evidence = []
            if f.get("quote") or f.get("page"):
                evidence.append(Evidence(kind="text", description="agent-cited evidence",
                                         page=f.get("page"), quote=f.get("quote")))
            out.append(Finding(
                detector=detector,
                category=category,
                severity=str(f.get("severity", "low")),
                confidence=str(f.get("confidence", "low")),
                title=str(f.get("title", ""))[:200],
                detail=str(f.get("detail", "")),
                evidence=evidence,
                recommendation=str(f.get("recommendation", "")),
            ))
        except Exception:
            continue
    return out


# --------------------------------------------------------------------------- statistics

STATS_SYSTEM = _SHARED_RULES + """
Your specialty: statistical reporting consistency.

What to do:
1. Read the paper text (including tables, which arrive as messy plain text).
2. Find reported descriptive statistics (means with sample sizes) that the
   regex scan missed — especially inside tables — and check them with grim_check.
   GRIM applies only when the underlying items are integer-valued (Likert,
   counts); say so in your finding when you assume it.
3. Find reported test statistics (t, F, chi2, r, z with df and p) in
   non-standard formats and check them with recompute_p.
4. Look for structural red flags you can quote: impossible degrees of freedom
   vs stated N, identical statistics repeated across different experiments,
   SDs that are impossible for the scale range.
"""

STATS_TOOLS = [
    {
        "name": "grim_check",
        "description": "GRIM test: can `mean` (as printed, e.g. '2.50') arise from n * n_items integer-valued observations? Returns applicability, consistency and nearest achievable means.",
        "input_schema": {
            "type": "object",
            "properties": {
                "mean": {"type": "string", "description": "The mean exactly as printed, keeping trailing zeros."},
                "n": {"type": "integer"},
                "n_items": {"type": "integer", "description": "Number of items averaged per observation (default 1)."},
            },
            "required": ["mean", "n"],
        },
    },
    {
        "name": "recompute_p",
        "description": "Recompute the two-tailed p-value for a reported test statistic, with rounding bounds. kinds: t (df1), F (df1, df2), chi2 (df1), r (df1 = n-2), z (no df).",
        "input_schema": {
            "type": "object",
            "properties": {
                "kind": {"type": "string", "enum": ["t", "F", "chi2", "r", "z"]},
                "statistic": {"type": "string", "description": "The statistic exactly as printed, e.g. '2.53'."},
                "df1": {"type": "number"},
                "df2": {"type": "number"},
            },
            "required": ["kind", "statistic"],
        },
    },
]


def _stats_handlers() -> dict[str, Any]:
    def _grim(mean: str, n: int, n_items: int = 1) -> dict:
        return grim.grim_check(str(mean), int(n), int(n_items)).to_dict()

    def _recompute(kind: str, statistic: str, df1: float | None = None,
                   df2: float | None = None) -> dict:
        p, lo, hi = pvalues.recompute_p(kind, str(statistic), df1, df2)
        return {"p_two_tailed": p, "p_low": lo, "p_high": hi,
                "note": "range reflects rounding of the reported statistic"}

    return {"grim_check": _grim, "recompute_p": _recompute}


def run_statistics_agent(client: anthropic.Anthropic, content: PaperContent,
                         prior: list[Finding]) -> list[Finding]:
    prior_lines = [f"- [{f.severity}] {f.title}" for f in prior if f.category == "statistics"]
    user = (
        "Deterministic scan findings already recorded (do not duplicate):\n"
        + ("\n".join(prior_lines) if prior_lines else "(none)")
        + "\n\n--- PAPER TEXT (per page) ---\n"
    )
    for i, page in enumerate(content.pages, start=1):
        user += f"\n===== page {i} =====\n{page}"
    payload = run_specialist(
        client,
        system=STATS_SYSTEM,
        user_content=_clip(user),
        tools=STATS_TOOLS,
        handlers=_stats_handlers(),
    )
    return _to_findings(payload, detector="agent:statistics", category="statistics")


# --------------------------------------------------------------------------- images

IMAGE_SYSTEM = _SHARED_RULES + """
Your specialty: figure/image integrity review. You receive image pairs that the
deterministic scan flagged as perceptual-hash duplicates (possibly mirrored or
rotated), plus any within-image copy-move candidates.

For each case, judge with your eyes:
- Is this a benign duplicate (journal logo, standard diagram, an explicitly
  reproduced panel, the same colorbar) or a concerning one (same blot/micrograph
  presented as different experiments, mirrored re-use)?
- For copy-move candidates: does the image visibly contain cloned regions, or is
  it repetitive natural structure (gel lanes, grids, text labels)?
Report one finding per case with your verdict, and adjust severity accordingly
(downgrade benign cases to info). Quote what you can see in the images.
"""


def _b64_png(img: PaperImage, max_side: int = 768) -> dict:
    pil = img.pil().convert("RGB")
    pil.thumbnail((max_side, max_side))
    buf = io.BytesIO()
    pil.save(buf, format="PNG")
    return {
        "type": "image",
        "source": {
            "type": "base64",
            "media_type": "image/png",
            "data": base64.standard_b64encode(buf.getvalue()).decode("ascii"),
        },
    }


def run_image_agent(client: anthropic.Anthropic, dup_pairs, copy_moves) -> list[Finding]:
    if not dup_pairs and not copy_moves:
        return []
    blocks: list[dict] = [{"type": "text", "text":
        "Review the flagged image cases below and submit one assessment finding per case."}]
    for idx, p in enumerate(dup_pairs[:8], start=1):
        blocks.append({"type": "text", "text":
            f"\nCASE D{idx}: near-duplicate pair, hamming distance {p.distance}/64, "
            f"transform '{p.transform}'.\nImage A = {p.a.label}:"})
        blocks.append(_b64_png(p.a))
        blocks.append({"type": "text", "text": f"Image B = {p.b.label}:"})
        blocks.append(_b64_png(p.b))
    for idx, h in enumerate(copy_moves[:4], start=1):
        blocks.append({"type": "text", "text":
            f"\nCASE C{idx}: possible internal copy-move in {h.image.label}, "
            f"{h.n_matches} matched keypoints, displacement ~({h.shift[0]:.0f}, {h.shift[1]:.0f}) px:"})
        blocks.append(_b64_png(h.image))
    payload = run_specialist(
        client,
        system=IMAGE_SYSTEM,
        user_content=blocks,
        tools=[],
        handlers={},
        max_turns=4,
    )
    return _to_findings(payload, detector="agent:image-review", category="image")


# --------------------------------------------------------------------------- references

REF_SYSTEM = _SHARED_RULES + """
Your specialty: reference integrity. You receive the paper's references section
and the deterministic Crossref scan results (missing DOIs, retracted citations).

What to do:
1. For references WITHOUT a DOI that look load-bearing, spot-check a few with
   search_crossref: does a work with that title/authors/year actually exist?
   Nonexistent references are a signature of undisclosed LLM-generated text.
2. For DOIs flagged as non-resolving, use lookup_doi / search_crossref to
   distinguish "mangled in the PDF" from "does not exist at all".
3. Note structural anomalies you can quote: citations whose titles do not match
   the claims they support, self-citation clusters, obviously templated lists.
Check at most 8 references with tools; prioritize the suspicious ones.
"""

REF_TOOLS = [
    {
        "name": "lookup_doi",
        "description": "Fetch Crossref metadata for a DOI. Returns existence, title, authors, year, and retraction notices.",
        "input_schema": {
            "type": "object",
            "properties": {"doi": {"type": "string"}},
            "required": ["doi"],
        },
    },
    {
        "name": "search_crossref",
        "description": "Bibliographic search on Crossref (title + authors + year as one query string). Returns top matches for verifying a reference exists.",
        "input_schema": {
            "type": "object",
            "properties": {"query": {"type": "string"}},
            "required": ["query"],
        },
    },
]


def _ref_handlers(http: httpx.Client) -> dict[str, Any]:
    def lookup_doi(doi: str) -> dict:
        url = f"{references.CROSSREF}/works/{urllib.parse.quote(doi, safe='')}"
        r = http.get(url)
        if r.status_code == 404:
            return {"doi": doi, "exists": False}
        r.raise_for_status()
        msg = r.json().get("message", {})
        notices = references.retraction_notices(doi, http) or []
        return {
            "doi": doi,
            "exists": True,
            "title": (msg.get("title") or [""])[0],
            "year": (msg.get("issued", {}).get("date-parts") or [[None]])[0][0],
            "authors": [f"{a.get('family', '')}" for a in (msg.get("author") or [])[:6]],
            "retraction_notices": notices,
        }

    def search_crossref(query: str) -> list[dict]:
        r = http.get(f"{references.CROSSREF}/works",
                     params={"query.bibliographic": query, "rows": 3})
        r.raise_for_status()
        items = r.json().get("message", {}).get("items", [])
        return [{
            "title": (it.get("title") or [""])[0],
            "year": (it.get("issued", {}).get("date-parts") or [[None]])[0][0],
            "doi": it.get("DOI"),
            "authors": [a.get("family", "") for a in (it.get("author") or [])[:6]],
        } for it in items]

    return {"lookup_doi": lookup_doi, "search_crossref": search_crossref}


def _references_section(content: PaperContent) -> str:
    text = content.full_text
    lowered = text.lower()
    for marker in ("\nreferences", "\nbibliography", "\nliterature cited"):
        pos = lowered.rfind(marker)
        if pos != -1:
            return text[pos:]
    return text[-15_000:]


def run_reference_agent(client: anthropic.Anthropic, content: PaperContent,
                        prior: list[Finding], scan: references.RefScan | None) -> list[Finding]:
    prior_lines = [f"- [{f.severity}] {f.title}" for f in prior
                   if f.category in ("reference", "integrity")]
    scan_summary = "(reference scan unavailable)"
    if scan is not None:
        scan_summary = json.dumps({
            "dois_checked": scan.checked,
            "non_resolving": scan.missing,
            "retracted_or_flagged": list(scan.retracted.keys()),
        }, ensure_ascii=False, indent=1)
    user = (
        "Deterministic scan findings already recorded (do not duplicate):\n"
        + ("\n".join(prior_lines) if prior_lines else "(none)")
        + f"\n\nDeterministic Crossref scan data:\n{scan_summary}"
        + "\n\n--- REFERENCES SECTION (extracted text) ---\n"
        + _clip(_references_section(content), 20_000)
    )
    http = references.make_client()
    try:
        payload = run_specialist(
            client,
            system=REF_SYSTEM,
            user_content=user,
            tools=REF_TOOLS,
            handlers=_ref_handlers(http),
        )
    finally:
        http.close()
    return _to_findings(payload, detector="agent:references", category="reference")
