# PaperAudit (明鉴)

**An open-source, multi-agent panel that screens published papers for research-integrity anomalies — and shows its work.**

PaperAudit ingests a paper (PDF), runs a set of *deterministic* integrity detectors, then convenes a panel of specialist AI reviewers that investigate with those same detectors as tools. A chair agent weighs the evidence and issues a triage verdict with a full, reproducible evidence trail.

> PaperAudit is a **screening tool, not a judge.** It surfaces anomalies that merit human review. It never declares fraud, and its automated verdict is a starting point for an editor or integrity officer — not a conclusion.

---

## Why this matters (and why nobody has built it)

Research fraud is a large, high-social-value problem with weak commercial incentives — exactly the "AI for Good / open science" gap:

- Image-duplication tools (Proofig, ImageTwin) exist but are **closed, expensive, and sold to large publishers.** Individual reviewers, small journals, and under-resourced institutions in most of the world have nothing.
- Point tools exist in isolation: `statcheck` for p-values, GRIM for means, PubPeer for crowd review. Nobody has **integrated the signals, wired them to an agent that can reason across them, and open-sourced the result.**
- Elisabeth Bik found thousands of problem papers largely *by eye.* That does not scale. A reusable, forkable screening layer does.

PaperAudit is the missing open-source integration layer.

## Design principle: deterministic evidence, AI judgement

The single most important design choice: **the AI never does the arithmetic.**

| Layer | Does | Confidence |
|---|---|---|
| **Deterministic detectors** | GRIM test, p-value recomputation, perceptual-hash image matching, Crossref/Retraction-Watch lookups | `certain` — reproducible, no model in the loop |
| **Specialist agents** | Read messy tables the regex missed, judge whether a duplicate figure is benign, spot-check suspicious references — *calling the deterministic detectors as tools* | model judgement, must be verified |
| **Adjudicator** | Weighs findings jointly, discounts weak evidence, assigns a risk tier | model judgement |

Every finding is anchored to concrete evidence: a page number, a verbatim quote, and/or a tool computation you can re-run by hand. This is what makes the output *transparent* rather than an opaform "trust me, it's fraud."

## What it detects today

**Statistics** (deterministic, `confidence: certain`)
- **GRIM** — reported means that are arithmetically impossible for the stated sample size (the test that exposed the Wansink case).
- **p-value recomputation** — recomputes two-tailed p from reported t / F / χ² / r / z statistics; flags *decision-flipping* errors (reported significant, actually not) at high severity.

**Image forensics** (deterministic + vision agent)
- **Cross-figure near-duplicates** via perceptual hashing over all 8 flip/rotation orientations — mirrored re-use is a classic manipulation signature.
- **Within-figure copy-move** via ORB keypoint clustering — cloned regions (bands, cells).
- A **vision agent** then judges each flagged pair (benign reproduced panel vs. concerning re-use).

**References** (deterministic, live Crossref)
- **Fabricated DOIs** — citations that resolve to nothing (an LLM-hallucination signature).
- **Retracted citations** — via Crossref's Retraction Watch integration.
- Whether the **paper itself** has been retracted.

## The agentic architecture

```
                 ┌──────────────────────────────────────────────┐
   paper.pdf ──▶ │  Ingest: text · figures · metadata           │
                 └───────────────┬──────────────────────────────┘
                                 ▼
                 ┌──────────────────────────────────────────────┐
                 │  Deterministic detectors (certain evidence)  │
                 │  GRIM · p-values · image hash · Crossref     │
                 └───────────────┬──────────────────────────────┘
                                 ▼
        ┌────────────────────────────────────────────────────────────┐
        │  Specialist panel (parallel) — each carries the detectors  │
        │  as callable tools and adds what the scan missed           │
        │   • Statistics agent   • Image-review agent (vision)       │
        │   • Reference agent (Crossref search)                      │
        └───────────────┬────────────────────────────────────────────┘
                        ▼
        ┌────────────────────────────────────────────────────────────┐
        │  Adjudicator — joint reasoning → risk tier + rationale     │
        │  clear · needs_review · high_concern                       │
        └───────────────┬────────────────────────────────────────────┘
                        ▼
              Markdown + JSON report (every finding evidence-linked)
```

Each specialist ends its run by calling a `submit_findings` tool, so the pipeline always receives a **structured, machine-readable hand-off** — the agents make real decisions, they don't stop at a chat message.

## Quickstart

```bash
python -m venv .venv && . .venv/Scripts/activate   # (or .venv/bin/activate on *nix)
pip install -e .

# 1. Generate the synthetic demo paper (contains 5 planted, known anomalies)
paperaudit demo

# 2. Deterministic-only screen — no API key, no network needed
paperaudit check examples/demo_paper.pdf --no-llm --offline

# 3. Add live reference verification (Crossref / Retraction Watch)
paperaudit check examples/demo_paper.pdf --no-llm

# 4. Full multi-agent panel review (needs Anthropic credentials)
export ANTHROPIC_API_KEY=sk-ant-...        # or: ant auth login
paperaudit check examples/demo_paper.pdf
```

Every run writes `<paper>.audit.md` (human) and `<paper>.audit.json` (machine). Exit code is `1` for `high_concern`, so it drops straight into CI or an editorial pipeline.

### Graceful degradation

PaperAudit is useful at every capability level:
- **No API key** → deterministic detectors + rule-based triage (still catches impossible statistics, image re-use, retracted citations).
- **No network** (`--offline`) → skips Crossref, everything else runs.
- **Full credentials** → the agent panel extends the findings and the adjudicator sets the tier.

## The demo paper

`paperaudit demo` builds a synthetic PDF with five planted anomalies, each with a ground-truth answer the detectors must hit:

1. A **GRIM-impossible mean** (`M = 3.33, N = 20` — 20 integers can't average to 3.33).
2. A **decision-flipping p-value** (`t(28) = 1.10, p = .002` — the true p is ≈ 0.28).
3. A **mirrored duplicate figure** captioned as an independent experiment.
4. A **fabricated DOI**.
5. A **retracted citation** (the Wakefield 1998 *Lancet* paper).

For real-world validation, point it at papers with **public retraction notices citing image or data problems** (via [Retraction Watch](http://retractiondatabase.org/)) — the retraction reason is the ground-truth label.

## Reusable components (fork these)

Everything is modular and independently importable — other grant/journal pipelines can adopt a single piece:

```python
from paperaudit.detectors.grim import grim_check
from paperaudit.detectors.pvalues import recompute_p
from paperaudit.detectors.image_dup import find_duplicate_pairs
from paperaudit.detectors.references import check_references
```

- `detectors/` — standalone, deterministic, unit-tested integrity checks.
- `ingest/` — PDF → text + figures + metadata.
- `agents/` — the specialist + adjudicator layer (swap in your own tools).
- `report/` — the `Finding`/`Report` schema, dedup, Markdown/JSON rendering.

## Tests

```bash
pip install -e ".[dev]"
pytest -q          # 26 tests: detectors, pipeline, agent tool-loop
```

The deterministic detectors are tested against known-answer cases (GRIM impossibility, p-value decision flips, mirrored-image detection, mocked-Crossref reference checks). The agent tool-loop is tested with a scripted fake client.

## Scope and honest limits

- PaperAudit checks **reported** statistics, **figure** re-use, and **citation** integrity. It **cannot validate raw data it never sees** — a clean report is not a clean bill of health.
- Agent findings are model judgements and can be wrong; they are labelled with lower confidence and must be independently verified.
- GRIM assumes integer-valued items; the tool says so in every GRIM finding.
- It is a **screening** tool. It rules items *in* for human review; it never rules misconduct *proven*.

## Model

Uses Anthropic Claude (default `claude-opus-4-8`) for the agent panel via the official SDK, with adaptive thinking and structured tool hand-offs. Credentials resolve from `ANTHROPIC_API_KEY`, `ANTHROPIC_AUTH_TOKEN`, or an `ant auth login` profile. Override the model with `--model`.

## License

MIT — see [LICENSE](LICENSE). Built for the GCC × ETH hackathon (Category 2: AI for Good / open science).
