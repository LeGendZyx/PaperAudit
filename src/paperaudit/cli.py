"""PaperAudit CLI.

    paperaudit check paper.pdf              full panel review (needs Anthropic auth)
    paperaudit check paper.pdf --no-llm     deterministic detectors only
    paperaudit check paper.pdf --offline    skip network (Crossref) checks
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
        model=args.model,
        progress=lambda msg: console.print(f"[dim]-> {msg}[/dim]"),
    )

    out_dir = pathlib.Path(args.out) if args.out else pdf.parent
    out_dir.mkdir(parents=True, exist_ok=True)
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
    p_check.add_argument("--model", default=None, help="override Anthropic model id")
    p_check.add_argument("--out", default=None, help="output directory for reports")
    p_check.set_defaults(func=_cmd_check)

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
