"""Render a Report to Markdown (human) — the JSON side is Report.to_json()."""

from __future__ import annotations

import datetime
import json

from .model import Finding, Report

TIER_LABEL = {
    "clear": "CLEAR — no unexplained anomalies",
    "needs_review": "NEEDS REVIEW — unexplained anomalies present",
    "high_concern": "HIGH CONCERN — decisive or reinforcing anomalies",
    "not_assessed": "NOT ASSESSED",
}

CATEGORY_TITLES = {
    "statistics": "Statistical consistency",
    "image": "Image forensics",
    "reference": "Reference integrity",
    "integrity": "Paper-level integrity",
}

DISCLAIMER = (
    "PaperAudit is a screening tool. Findings are *anomalies that merit human "
    "review*, not determinations of misconduct. Deterministic findings "
    "(confidence: certain) are reproducible arithmetic; agent findings are "
    "model judgements and must be independently verified before any action."
)


def render_markdown(report: Report) -> str:
    now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    counts = report.counts()
    lines: list[str] = []
    lines.append("# PaperAudit integrity screening report")
    lines.append("")
    lines.append(f"**Paper:** {report.title_guess}  ")
    lines.append(f"**File:** `{report.paper_path}`  ")
    panel = f"yes ({report.llm_provider})" if report.llm_used else "no (deterministic only)"
    lines.append(f"**Pages:** {report.n_pages} · **Generated:** {now} · **AI panel:** {panel}")
    lines.append("")
    lines.append(f"## Verdict: {TIER_LABEL.get(report.risk_tier, report.risk_tier)}")
    lines.append("")
    if report.executive_summary:
        lines.append(report.executive_summary)
        lines.append("")
    lines.append(f"Findings: **{counts['high']} high**, {counts['medium']} medium, "
                 f"{counts['low']} low, {counts['info']} info.")
    lines.append("")
    if report.rationale:
        lines.append("### Panel rationale")
        lines.append("")
        lines.append(report.rationale)
        lines.append("")
    if report.recommended_actions:
        lines.append("### Recommended actions")
        lines.append("")
        for a in report.recommended_actions:
            lines.append(f"- {a}")
        lines.append("")

    if report.lead_plan:
        lp = report.lead_plan
        lines.append("### Lead reviewer's plan")
        lines.append("")
        lines.append(f"Convened specialists: **{', '.join(lp.get('convene', [])) or 'none'}**.")
        if lp.get("rationale"):
            lines.append("")
            lines.append(lp["rationale"])
        lines.append("")

    if report.attestation:
        att = report.attestation
        receipt = att.get("chain_receipt", {})
        lines.append("### On-chain attestation")
        lines.append("")
        lines.append(f"- **Attestation:** `{att.get('attestation_hash', '')}`")
        lines.append(f"- **Content (PDF) hash:** `{att.get('content_hash', '')}`")
        lines.append(f"- **Paper id:** `{att.get('paper_id', '')}` · tier `{att.get('risk_tier', '')}`")
        if receipt.get("submitted"):
            lines.append(f"- **Recorded on chain:** tx `{receipt.get('tx_hash', '')}` "
                         f"in block {receipt.get('block', '')}")
        elif receipt:
            lines.append(f"- **Status:** prepared, not submitted — {receipt.get('reason', '')}")
        lines.append("")

    by_cat: dict[str, list[Finding]] = {}
    for f in report.findings:
        by_cat.setdefault(f.category, []).append(f)

    sev_order = {"high": 0, "medium": 1, "low": 2, "info": 3}
    for cat in ("integrity", "statistics", "image", "reference"):
        items = by_cat.get(cat)
        if not items:
            continue
        items.sort(key=lambda f: sev_order.get(f.severity, 9))
        lines.append(f"## {CATEGORY_TITLES.get(cat, cat)} ({len(items)})")
        lines.append("")
        for i, f in enumerate(items, start=1):
            lines.append(f"### {i}. [{f.severity.upper()} / confidence: {f.confidence}] {f.title}")
            lines.append("")
            lines.append(f"*Detector:* `{f.detector}`")
            lines.append("")
            lines.append(f.detail)
            lines.append("")
            for e in f.evidence:
                loc = f" (page {e.page})" if e.page else ""
                lines.append(f"- **Evidence — {e.description}{loc}**")
                if e.quote:
                    lines.append(f"  > {e.quote.strip()}")
                if e.data:
                    lines.append("  ```json")
                    lines.append("  " + json.dumps(e.data, ensure_ascii=False, default=str))
                    lines.append("  ```")
            if f.recommendation:
                lines.append("")
                lines.append(f"**Recommended check:** {f.recommendation}")
            lines.append("")

    if not report.findings:
        lines.append("## No findings")
        lines.append("")
        lines.append("All scans came back clean. Note the limits of scope: PaperAudit checks "
                     "reported statistics, figure image re-use, and citation integrity — it "
                     "cannot validate raw data it never sees.")
        lines.append("")

    if report.notes:
        lines.append("## Run notes")
        lines.append("")
        for n in report.notes:
            lines.append(f"- {n}")
        lines.append("")

    lines.append("---")
    lines.append("")
    lines.append(f"*{DISCLAIMER}*")
    lines.append("")
    return "\n".join(lines)
