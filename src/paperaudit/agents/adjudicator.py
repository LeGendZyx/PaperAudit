"""Adjudicator: cross-examines all findings and issues the panel verdict.

Provider-neutral — the backend returns the verdict as a dict (Claude via
structured outputs, DeepSeek via JSON mode).
"""

from __future__ import annotations

import json

from ..report.model import Finding, Report, rule_based_tier
from .backends import Backend

ADJUDICATOR_SYSTEM = """
You chair PaperAudit, a research-integrity screening panel. Specialist reviewers
(statistics, image forensics, references) have submitted evidence-anchored
findings about one paper. Your job:

1. Weigh the findings jointly. Independent anomalies that reinforce each other
   (e.g. impossible statistics AND reused images) matter more than the sum of
   their severities; isolated low-severity items usually mean a "clear" verdict
   with notes.
2. Discount findings whose evidence is weak or that have obvious benign
   explanations, and say why.
3. Assign exactly one risk tier:
   - "clear": no anomaly, or only trivial/explainable ones.
   - "needs_review": real unexplained anomalies; an editor/institution should
     take a careful look.
   - "high_concern": anomalies that are individually decisive (arithmetically
     impossible results, mirrored image re-use across experiments, fabricated
     citations) or a reinforcing cluster.

You are a screening tool, not a court. Never assert misconduct; describe what
the evidence does and does not establish. Write for a journal editor.
"""


def _findings_digest(findings: list[Finding]) -> str:
    items = []
    for i, f in enumerate(findings, start=1):
        ev = "; ".join(
            filter(None, [
                f"p.{e.page}" if e.page else None,
                f"quote: {e.quote[:160]}" if e.quote else None,
                f"data: {json.dumps(e.data, ensure_ascii=False, default=str)[:400]}" if e.data else None,
            ])
        ) or "(no structured evidence)"
        items.append(
            f"[{i}] ({f.category} / {f.detector}) severity={f.severity} "
            f"confidence={f.confidence}\n    {f.title}\n    {f.detail}\n    evidence: {ev}"
        )
    return "\n".join(items) if items else "(no findings — all scans clean)"


def adjudicate(backend: Backend, report: Report, findings: list[Finding]) -> None:
    """Fill risk_tier / executive_summary / rationale / recommended_actions on `report`."""
    user = (
        f"Paper: {report.title_guess}\nPages: {report.n_pages}\n"
        f"Rule-based floor tier (severity-only, no judgement): {rule_based_tier(findings)}\n\n"
        f"Panel findings:\n{_findings_digest(findings)}\n\n"
        "Issue the panel verdict."
    )
    verdict = backend.adjudicate(system=ADJUDICATOR_SYSTEM, user=user)
    report.risk_tier = verdict["risk_tier"]
    report.executive_summary = verdict.get("executive_summary", "")
    report.rationale = verdict.get("rationale", "")
    report.recommended_actions = list(verdict.get("recommended_actions", []))
