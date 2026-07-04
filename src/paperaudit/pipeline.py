"""Pipeline: ingest → deterministic detectors → specialist agents → adjudicator.

Degrades gracefully:
  * no network  → reference checks report themselves unavailable;
  * no LLM auth → deterministic findings + rule-based triage (still useful);
  * LLM available → agents extend the findings and an adjudicator sets the tier.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from typing import Callable

import anthropic

from .agents import adjudicate, make_client, run_image_agent, run_reference_agent, run_statistics_agent
from .agents.client import DEFAULT_MODEL
from .detectors.grim import scan_text_for_grim
from .detectors.image_dup import scan_images
from .detectors.pvalues import scan_text_for_pvalues
from .detectors.references import check_references
from .ingest.pdf import load_paper
from .report.model import Report, dedup_findings, rule_based_tier


def audit(
    path: str,
    *,
    use_llm: bool = True,
    offline: bool = False,
    max_refs: int = 25,
    model: str | None = None,
    progress: Callable[[str], None] = lambda msg: None,
) -> Report:
    progress("Parsing PDF (text, images, metadata)...")
    content = load_paper(path)
    report = Report(paper_path=path, title_guess=content.title_guess, n_pages=content.n_pages)

    progress("Statistics scan: GRIM + p-value recomputation...")
    report.findings += scan_text_for_grim(content.pages)
    report.findings += scan_text_for_pvalues(content.pages)

    progress(f"Image forensics: {len(content.images)} figures, perceptual hash + copy-move...")
    image_findings, dup_pairs, copy_moves = scan_images(content.images)
    report.findings += image_findings

    ref_scan = None
    if offline:
        report.notes.append("Reference verification skipped (--offline).")
    else:
        progress("Reference check: Crossref existence + Retraction Watch...")
        ref_findings, ref_scan = check_references(content.pages, max_dois=max_refs)
        report.findings += ref_findings

    report.findings = dedup_findings(report.findings)

    if not use_llm:
        report.notes.append("LLM review skipped; risk tier is rule-based (severity only).")
        report.risk_tier = rule_based_tier(report.findings)
        return report

    progress("Convening AI review panel (statistics / images / references)...")

    # Fail fast before spinning up three parallel agents: construct the client and
    # run one cheap auth-gated probe (count_tokens). Auth resolves lazily, so the
    # real check is the request, not the constructor — and it may surface as a
    # TypeError ("Could not resolve authentication method") rather than a 401.
    client = None
    unavailable_note = None
    try:
        client = make_client()
        client.messages.count_tokens(model=model or DEFAULT_MODEL,
                                     messages=[{"role": "user", "content": "ping"}])
    except anthropic.APIConnectionError:
        unavailable_note = "LLM review unavailable: cannot reach the Anthropic API (network)."
    except anthropic.AuthenticationError:
        unavailable_note = ("LLM review unavailable: Anthropic credentials were rejected (401). "
                            "Check ANTHROPIC_API_KEY and re-run.")
    except Exception:
        unavailable_note = ("LLM review unavailable: no Anthropic credentials. Set "
                            "ANTHROPIC_API_KEY (or run `ant auth login`) and re-run for the "
                            "full panel review.")
    if unavailable_note is not None:
        report.notes.append(unavailable_note)
        report.risk_tier = rule_based_tier(report.findings)
        return report

    try:
        deterministic = list(report.findings)
        with ThreadPoolExecutor(max_workers=3) as pool:
            fut_stats = pool.submit(run_statistics_agent, client, content, deterministic)
            fut_imgs = pool.submit(run_image_agent, client, dup_pairs, copy_moves)
            fut_refs = None
            if not offline:
                fut_refs = pool.submit(run_reference_agent, client, content, deterministic, ref_scan)
            report.findings += fut_stats.result()
            report.findings += fut_imgs.result()
            if fut_refs is not None:
                report.findings += fut_refs.result()

        report.findings = dedup_findings(report.findings)
        progress("Adjudicating panel verdict...")
        adjudicate(client, report, report.findings, model=model)
        report.llm_used = True
    except anthropic.AuthenticationError:
        report.notes.append(
            "LLM review unavailable: Anthropic credentials were rejected (401). "
            "Check ANTHROPIC_API_KEY and re-run."
        )
        report.risk_tier = rule_based_tier(report.findings)
    except anthropic.APIConnectionError:
        report.notes.append("LLM review unavailable: cannot reach the Anthropic API (network).")
        report.risk_tier = rule_based_tier(report.findings)
    except Exception as exc:
        report.notes.append(f"LLM review failed ({type(exc).__name__}: {exc}); "
                            "risk tier is rule-based.")
        report.risk_tier = rule_based_tier(report.findings)

    if report.risk_tier == "not_assessed":
        report.risk_tier = rule_based_tier(report.findings)
    return report
