"""PaperAudit CLI.

    paperaudit check paper.pdf              full panel review (needs Anthropic auth)
    paperaudit check paper.pdf --no-llm     deterministic detectors only
    paperaudit check paper.pdf --offline    skip network (Crossref) checks
    paperaudit check paper.pdf --publish-chain  attest a flagged paper on chain
    paperaudit chain paper.attestation.json     verify / submit a saved attestation
    paperaudit demo                         generate the synthetic demo paper

Exit codes: 0 = clear/needs_review, 1 = high_concern, 2 = error.
"""

from __future__ import annotations

import argparse
import pathlib
import sys

# On non-UTF-8 consoles (e.g. GBK on Chinese Windows) rich's legacy renderer
# raises UnicodeEncodeError. Reconfigure to UTF-8 before rich inspects the stream.
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    except (AttributeError, ValueError):
        pass

from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from .pipeline import audit
from .report.render import render_markdown

console = Console()

TIER_STYLE = {
    "clear": "bold green",
    "needs_review": "bold yellow",
    "high_concern": "bold red",
    "not_assessed": "dim",
}


def _cmd_check(args: argparse.Namespace) -> int:
    pdf = pathlib.Path(args.paper)
    if not pdf.exists():
        console.print(f"[red]No such file:[/red] {pdf}")
        return 2

    report = audit(
        str(pdf),
        use_llm=not args.no_llm,
        offline=args.offline,
        max_refs=args.max_refs,
        provider=args.provider,
        model=args.model,
        base_url=args.base_url,
        progress=lambda msg: console.print(f"[dim]-> {msg}[/dim]"),
    )

    out_dir = pathlib.Path(args.out) if args.out else pdf.parent
    out_dir.mkdir(parents=True, exist_ok=True)

    # On-chain collection: flagged papers can be attested to an append-only ledger.
    if args.publish_chain:
        _publish_to_chain(report, pdf, out_dir, doi=args.doi, uri=args.chain_uri)

    md_path = out_dir / (pdf.stem + ".audit.md")
    json_path = out_dir / (pdf.stem + ".audit.json")
    md_path.write_text(render_markdown(report), encoding="utf-8")
    json_path.write_text(report.to_json(), encoding="utf-8")

    table = Table(title=f"Findings — {report.title_guess[:60]}", show_lines=False)
    table.add_column("sev", width=6)
    table.add_column("conf", width=7)
    table.add_column("category", width=10)
    table.add_column("finding")
    sev_style = {"high": "red", "medium": "yellow", "low": "cyan", "info": "dim"}
    order = {"high": 0, "medium": 1, "low": 2, "info": 3}
    for f in sorted(report.findings, key=lambda f: order.get(f.severity, 9)):
        table.add_row(f"[{sev_style.get(f.severity, '')}]{f.severity}[/]",
                      f.confidence, f.category, f.title)
    if report.findings:
        console.print(table)
    else:
        console.print("[green]No findings.[/green]")

    style = TIER_STYLE.get(report.risk_tier, "")
    body = f"[{style}]{report.risk_tier.upper()}[/]"
    if report.executive_summary:
        body += f"\n\n{report.executive_summary}"
    for n in report.notes:
        body += f"\n[dim]note: {n}[/dim]"
    console.print(Panel(body, title="PaperAudit verdict", expand=False))
    console.print(f"Report written to [bold]{md_path}[/bold] and [bold]{json_path}[/bold]")

    return 1 if report.risk_tier == "high_concern" else 0


def _publish_to_chain(report, pdf: pathlib.Path, out_dir: pathlib.Path,
                      *, doi: str | None, uri: str) -> None:
    from .chain import build_attestation, publish

    att = build_attestation(report, pdf_path=str(pdf), doi=doi, uri=uri)
    if att is None:
        console.print("[dim]Chain: paper is not flagged (clear/unassessed) — "
                      "nothing collected. Only needs_review/high_concern is published.[/dim]")
        return
    report.attestation = att
    att_path = out_dir / (pdf.stem + ".attestation.json")
    import json as _json
    att_path.write_text(_json.dumps(att, indent=2, ensure_ascii=False), encoding="utf-8")

    receipt = publish(att, uri=uri)
    report.attestation = {**att, "chain_receipt": receipt}
    if receipt.get("submitted"):
        console.print(Panel(
            f"[bold green]Recorded on chain[/bold green]\n"
            f"tx: {receipt['tx_hash']}\nblock: {receipt['block']}\n"
            f"attestation: {att['attestation_hash']}",
            title="On-chain collection", expand=False))
    else:
        console.print(Panel(
            f"[yellow]Attestation prepared but not submitted[/yellow]\n"
            f"reason: {receipt.get('reason')}\n"
            f"attestation: {att['attestation_hash']}\n"
            f"written to: {att_path}",
            title="On-chain collection", expand=False))


def _cmd_chain(args: argparse.Namespace) -> int:
    import json as _json

    from .chain import publish, verify_attestation

    att_path = pathlib.Path(args.attestation)
    if not att_path.exists():
        console.print(f"[red]No such attestation file:[/red] {att_path}")
        return 2
    att = _json.loads(att_path.read_text(encoding="utf-8"))
    att.pop("chain_receipt", None)  # ignore a previously attached receipt

    check = verify_attestation(att)
    if not check["ok"]:
        console.print(f"[red]Attestation hash mismatch[/red] — record may be tampered.\n"
                      f"expected {check['expected']}\nfound    {check['found']}")
        return 2
    console.print(f"[green]Attestation intact[/green] ({att['attestation_hash']})")

    if args.verify_only:
        return 0
    receipt = publish(att, uri=att.get("uri", ""))
    console.print(_json.dumps(receipt, indent=2, ensure_ascii=False))
    return 0 if receipt.get("submitted") else 0


def _cmd_serve(args: argparse.Namespace) -> int:
    try:
        import uvicorn
    except ImportError:
        console.print("[red]Web deps missing.[/red] Install with: pip install 'paperaudit[web]'")
        return 2
    console.print(f"PaperAudit web UI on [bold]http://{args.host}:{args.port}[/bold]  (Ctrl+C to stop)")
    uvicorn.run("paperaudit.web.app:app", host=args.host, port=args.port, reload=args.reload)
    return 0


def _cmd_demo(args: argparse.Namespace) -> int:
    from .demo import build

    out = pathlib.Path(args.out or "examples/demo_paper.pdf")
    out.parent.mkdir(parents=True, exist_ok=True)
    build(str(out))
    console.print(f"Synthetic problem paper written to [bold]{out}[/bold]")
    console.print("It contains: a GRIM-impossible mean, a decision-flipping p-value, "
                  "a mirrored duplicate figure, a fabricated DOI and a retracted citation.")
    console.print(f"Try:  paperaudit check {out}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="paperaudit",
                                     description="Multi-agent research-integrity screening.")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_check = sub.add_parser("check", help="screen a paper (PDF)")
    p_check.add_argument("paper", help="path to the PDF")
    p_check.add_argument("--no-llm", action="store_true", help="deterministic detectors only")
    p_check.add_argument("--offline", action="store_true", help="skip Crossref network checks")
    p_check.add_argument("--max-refs", type=int, default=25, help="max DOIs to verify (default 25)")
    p_check.add_argument("--provider", default=None,
                         help="LLM provider: anthropic (default) | deepseek | openai | "
                              "custom. Or set PAPERAUDIT_PROVIDER.")
    p_check.add_argument("--model", default=None, help="override the model id for the provider")
    p_check.add_argument("--base-url", default=None,
                         help="override the OpenAI-compatible base URL (for custom endpoints)")
    p_check.add_argument("--out", default=None, help="output directory for reports")
    p_check.add_argument("--publish-chain", action="store_true",
                         help="if the paper is flagged, write an attestation and record it "
                              "on the PaperAuditRegistry (needs PAPERAUDIT_CHAIN_* env; "
                              "otherwise writes a prepared, unsubmitted attestation)")
    p_check.add_argument("--doi", default=None,
                         help="paper DOI for the on-chain attestation (else the PDF hash is used)")
    p_check.add_argument("--chain-uri", default="",
                         help="optional URI to the full report to embed in the attestation")
    p_check.set_defaults(func=_cmd_check)

    p_chain = sub.add_parser("chain", help="verify / submit a saved attestation to the registry")
    p_chain.add_argument("attestation", help="path to a *.attestation.json file")
    p_chain.add_argument("--verify-only", action="store_true",
                         help="only recompute and check the attestation hash; do not submit")
    p_chain.set_defaults(func=_cmd_chain)

    p_serve = sub.add_parser("serve", help="run the web UI locally")
    p_serve.add_argument("--host", default="127.0.0.1")
    p_serve.add_argument("--port", type=int, default=8000)
    p_serve.add_argument("--reload", action="store_true", help="auto-reload on code change (dev)")
    p_serve.set_defaults(func=_cmd_serve)

    p_demo = sub.add_parser("demo", help="generate the synthetic demo paper")
    p_demo.add_argument("--out", default=None, help="output PDF path")
    p_demo.set_defaults(func=_cmd_demo)

    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except KeyboardInterrupt:
        console.print("[red]interrupted[/red]")
        return 2


if __name__ == "__main__":
    sys.exit(main())
