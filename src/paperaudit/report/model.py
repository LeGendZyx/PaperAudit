"""Data model for findings and the final integrity report.

Design rule: PaperAudit never declares fraud. A Finding records an *anomaly*
with evidence attached; severity says how bad it would be if the anomaly is
real, confidence says how sure the detector is that the anomaly exists.
Deterministic detectors (pure arithmetic) use confidence="certain".
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field

SEVERITIES = ("info", "low", "medium", "high")
CONFIDENCES = ("certain", "high", "medium", "low")
RISK_TIERS = ("clear", "needs_review", "high_concern", "not_assessed")


@dataclass
class Evidence:
    kind: str  # "computation" | "text" | "image" | "external"
    description: str
    page: int | None = None  # 1-based
    quote: str | None = None
    data: dict | None = None


@dataclass
class Finding:
    detector: str  # e.g. "pvalue", "grim", "image_duplicate", "reference", "agent:statistics"
    category: str  # "statistics" | "image" | "reference" | "integrity"
    severity: str  # one of SEVERITIES
    confidence: str  # one of CONFIDENCES
    title: str
    detail: str
    evidence: list[Evidence] = field(default_factory=list)
    recommendation: str = ""

    def __post_init__(self) -> None:
        if self.severity not in SEVERITIES:
            self.severity = "info"
        if self.confidence not in CONFIDENCES:
            self.confidence = "low"


@dataclass
class Report:
    paper_path: str
    title_guess: str
    n_pages: int
    findings: list[Finding] = field(default_factory=list)
    risk_tier: str = "not_assessed"
    executive_summary: str = ""
    rationale: str = ""
    recommended_actions: list[str] = field(default_factory=list)
    llm_used: bool = False
    llm_provider: str = ""
    lead_plan: dict = field(default_factory=dict)
    attestation: dict = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)

    def counts(self) -> dict[str, int]:
        out = {s: 0 for s in SEVERITIES}
        for f in self.findings:
            out[f.severity] += 1
        return out

    def to_dict(self) -> dict:
        return asdict(self)

    def to_json(self, indent: int = 2) -> str:
        return json.dumps(self.to_dict(), indent=indent, ensure_ascii=False, default=str)


def dedup_findings(findings: list[Finding]) -> list[Finding]:
    """Collapse identical findings (same detector + title), merging evidence.

    The same statistic often appears in both the abstract and the results, so a
    deterministic detector legitimately fires twice; report it once and keep all
    the page locations as evidence.
    """
    out: list[Finding] = []
    index: dict[tuple[str, str], Finding] = {}
    for f in findings:
        key = (f.detector, f.title)
        if key in index:
            existing = index[key]
            seen = {(e.page, e.quote) for e in existing.evidence}
            for e in f.evidence:
                if (e.page, e.quote) not in seen:
                    existing.evidence.append(e)
                    seen.add((e.page, e.quote))
        else:
            index[key] = f
            out.append(f)
    return out


def rule_based_tier(findings: list[Finding]) -> str:
    """Fallback triage when no LLM adjudicator is available.

    Only medium+ severity moves the tier; info/low alone stay "clear".
    """
    sev = {f.severity for f in findings}
    if "high" in sev:
        return "high_concern"
    if "medium" in sev:
        return "needs_review"
    return "clear"
