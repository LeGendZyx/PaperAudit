"""Pipeline: ingest → deterministic detectors → specialist agents → adjudicator.

Degrades gracefully:
  * no network  → reference checks report themselves unavailable;
  * no LLM auth → deterministic findings + rule-based triage (still useful);
  * LLM available → agents extend the findings and an adjudicator sets the tier.

Provider-agnostic: the agent panel runs on Claude or on any OpenAI-compatible
endpoint (DeepSeek, …), selected via `provider`. DeepSeek has no vision, so the
image-review agent is skipped there — but the deterministic image-duplication
detection still runs, since it uses no LLM.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from typing import Callable

from .agents import (
    BackendUnavailable,
    adjudicate,
    build_backend,
    resolve_config,
    run_image_agent,
    run_lead_planner,
    run_reference_agent,
    run_statistics_agent,
)
from .detectors.grim import scan_text_for_grim
from .detectors.image_dup import scan_images
from .detectors.pvalues import scan_text_for_pvalues
from .detectors.references import check_references
from .ingest.pdf import load_paper
from .report.model import Report, dedup_findings, rule_based_tier

_UNAVAILABLE_MSG = {
    "auth": ("LLM review unavailable: missing/invalid credentials for provider '{p}'. "
             "Set {env} (or the provider's key) and re-run for the full panel review."),
    "network": "LLM review unavailable: cannot reach provider '{p}' (network).",
    "other": "LLM review unavailable for provider '{p}': {msg}",
}


def audit(
    path: str,
    *,
    use_llm: bool = True,
    offline: bool = False,
    max_refs: int = 25,
    provider: str | None = None,
    model: str | None = None,
    base_url: str | None = None,
    api_key: str | None = None,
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

    cfg = resolve_config(provider=provider, model=model, base_url=base_url, api_key=api_key)
    progress(f"Convening AI review panel via {cfg.provider} ({cfg.model})...")

    # Fail fast before spinning up the panel: build + probe the backend once.
    backend = None
    try:
        backend = build_backend(cfg)
        backend.probe()
    except BackendUnavailable as exc:
        tmpl = _UNAVAILABLE_MSG.get(exc.reason, _UNAVAILABLE_MSG["other"])
        report.notes.append(tmpl.format(p=cfg.provider, env=cfg.api_key_env, msg=exc))
        report.risk_tier = rule_based_tier(report.findings)
        return report
    except Exception as exc:
        report.notes.append(f"LLM review unavailable for provider '{cfg.provider}': {exc}")
        report.risk_tier = rule_based_tier(report.findings)
        return report

    has_image_cases = bool(dup_pairs or copy_moves)
    if not backend.supports_vision and has_image_cases:
        report.notes.append(
            f"Image-review agent skipped: provider '{cfg.provider}' has no vision support. "
            "Deterministic image-duplication detection still applied."
        )

    try:
        deterministic = list(report.findings)

        # Lead reviewer decides which specialists are worth convening for THIS paper.
        # Only offer specialists that can actually do something this run.
        available = ["statistics"]
        if backend.supports_vision and has_image_cases:
            available.append("image")
        if not offline:
            available.append("references")
        progress("Lead reviewer planning the panel...")
        try:
            plan = run_lead_planner(backend, content, deterministic, available=available)
        except Exception as exc:
            plan = {"convene": available, "rationale": f"(planning failed: {exc}; convened all)",
                    "priorities": ""}
        report.lead_plan = plan
        convene = set(plan["convene"])
        skipped = [s for s in available if s not in convene]
        if skipped:
            report.notes.append(
                f"Lead reviewer convened {sorted(convene)}, stood down {skipped}: "
                f"{plan.get('rationale', '')}".strip())

        with ThreadPoolExecutor(max_workers=3) as pool:
            fut_stats = (pool.submit(run_statistics_agent, backend, content, deterministic)
                         if "statistics" in convene else None)
            fut_imgs = (pool.submit(run_image_agent, backend, dup_pairs, copy_moves)
                        if "image" in convene else None)
            fut_refs = (pool.submit(run_reference_agent, backend, content, deterministic, ref_scan)
                        if "references" in convene else None)
            if fut_stats is not None:
                report.findings += fut_stats.result()
            if fut_imgs is not None:
                report.findings += fut_imgs.result()
            if fut_refs is not None:
                report.findings += fut_refs.result()

        report.findings = dedup_findings(report.findings)
        progress("Adjudicating panel verdict...")
        adjudicate(backend, report, report.findings)
        report.llm_used = True
        report.llm_provider = backend.name
    except BackendUnavailable as exc:
        report.notes.append(f"LLM review interrupted ({exc.reason}): {exc}; risk tier is rule-based.")
        report.risk_tier = rule_based_tier(report.findings)
    except Exception as exc:
        report.notes.append(f"LLM review failed ({type(exc).__name__}: {exc}); "
                            "risk tier is rule-based.")
        report.risk_tier = rule_based_tier(report.findings)

    if report.risk_tier == "not_assessed":
        report.risk_tier = rule_based_tier(report.findings)
    return report
