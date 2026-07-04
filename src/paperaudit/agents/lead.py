"""The lead reviewer — an orchestrator agent that plans the panel.

Without this, the pipeline convened all three specialists unconditionally: the
agency lived only in the leaf reviewers, while the orchestration was fixed Python
control flow. The lead reviewer moves the *convene / skip / prioritise* decision
into the model. It reads the paper's front matter and the deterministic scan,
then decides which specialists are worth spending agent effort on for THIS paper
(a purely theoretical paper may need no image forensics; a paper with no
inferential statistics may need no statistics deep-dive). This makes the whole
system agent-driven rather than a fixed workflow with agentic leaves.

It is a *planning* decision, not a verdict: skipping a specialist never suppresses
the deterministic findings, which always run. Worst case (a malformed plan) it
falls back to convening everyone, so it can only ever focus effort, never blind
the panel.
"""

from __future__ import annotations

from ..ingest.pdf import PaperContent
from ..report.model import Finding
from .backends import Backend

LEAD_SYSTEM = """
You are the lead reviewer chairing PaperAudit, an open-source research-integrity
screening panel. Three specialist reviewers are available to convene:

- "statistics": reads the text/tables for reported means and test statistics and
  checks them with deterministic tools (GRIM, p-value recomputation). Convene it
  when the paper reports descriptive or inferential statistics.
- "image": vision review of figures the deterministic scan flagged as
  near-duplicate or copy-move. Only useful when such image cases exist AND the
  active model supports vision.
- "references": verifies DOIs/citations against Crossref (fabricated or retracted
  references). Convene it when the paper has a substantive reference list and
  network checks are available.

You have already been given: the paper's front matter, what the deterministic
scan found, and which specialists are technically available for this run. Decide
which specialists are worth the agent effort for THIS paper, and say why.

Guidance:
- Convening a specialist that has nothing to work on wastes tokens; skipping one
  that could catch something is worse. When unsure, convene it.
- Never list a specialist that is marked unavailable for this run.
- The deterministic detectors run regardless of your plan — you are allocating
  where the AGENTS dig deeper, not deciding what gets checked at all.
"""


def _digest(findings: list[Finding]) -> str:
    if not findings:
        return "(deterministic scan found nothing)"
    lines = [f"- [{f.severity}] ({f.category}) {f.title}" for f in findings]
    return "\n".join(lines)


def run_lead_planner(
    backend: Backend,
    content: PaperContent,
    deterministic: list[Finding],
    *,
    available: list[str],
    front_chars: int = 4000,
) -> dict:
    """Ask the lead reviewer which specialists to convene. Returns a plan dict
    with keys: convene (list), rationale (str), priorities (str). `available`
    lists the specialists that are technically possible this run (e.g. "image"
    is dropped when the model has no vision or there are no flagged figures)."""
    front = content.full_text[:front_chars]
    user = (
        f"Paper title (guess): {content.title_guess}\n"
        f"Pages: {content.n_pages} · Figures extracted: {len(content.images)}\n"
        f"Specialists AVAILABLE this run (choose only from these): {available}\n\n"
        f"Deterministic scan results so far:\n{_digest(deterministic)}\n\n"
        f"--- PAPER FRONT MATTER (title, abstract, intro) ---\n{front}\n\n"
        "Return your plan: which of the available specialists to convene, and why."
    )
    plan = backend.plan(system=LEAD_SYSTEM, user=user)
    # Enforce availability: the model must not convene an unavailable specialist.
    plan["convene"] = [s for s in plan.get("convene", []) if s in available]
    if not plan["convene"]:
        plan["convene"] = list(available)
    return plan
