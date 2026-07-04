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
        │  Lead reviewer (orchestrator agent) — reads the paper +    │
        │  the scan, DECIDES which specialists to convene for it     │
        └───────────────┬────────────────────────────────────────────┘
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
                        │
                        ▼  (optional, flagged papers only)
        ┌────────────────────────────────────────────────────────────┐
        │  On-chain attestation → PaperAuditRegistry (append-only)   │
        └────────────────────────────────────────────────────────────┘
```

The agency is not confined to leaf nodes. A **lead reviewer** agent plans the panel — it reads the paper's front matter and the deterministic scan, then decides which specialists are worth convening for *this* paper (a purely theoretical paper needs no image forensics; a paper with no statistics needs no statistics deep-dive). This makes the whole system agent-driven, not a fixed workflow with agentic leaves. Skipping a specialist never suppresses the deterministic detectors — they always run — so the lead can only focus effort, never blind the panel.

Each specialist ends its run by calling a `submit_findings` tool, so the pipeline always receives a **structured, machine-readable hand-off** — the agents make real decisions, they don't stop at a chat message.

## On-chain collection of flagged papers (Ethereum)

When a paper is flagged (`needs_review` / `high_concern`), PaperAudit can record an **immutable, publicly verifiable attestation** on an append-only Ethereum registry — a shared "collection" of screened-and-flagged papers that no single publisher controls.

What goes on chain is a **privacy-preserving fingerprint**, not the paper or the accusations:

- the paper's identity (DOI, or the SHA-256 of the exact PDF screened),
- the SHA-256 of the PDF bytes (so anyone with the file can prove it's the one screened),
- the risk tier + a SHA-256 of the findings digest (so a full off-chain report can be proven to match — without publishing it),
- the tool version and a UTC timestamp.

It is explicitly **not a verdict of misconduct**: an attestation says "this file was flagged for human review at this time," pointing to an off-chain evidence report by hash. `clear` screenings are never collected.

```bash
# Attest a flagged paper. With no chain configured it writes a prepared,
# unsubmitted attestation (so a demo works with zero setup):
paperaudit check paper.pdf --publish-chain --doi 10.1234/abcd

# Configure a chain to actually submit (keys stay in env, never in git):
export PAPERAUDIT_CHAIN_RPC=https://sepolia.infura.io/v3/...
export PAPERAUDIT_CHAIN_KEY=0x...            # submitter private key
export PAPERAUDIT_CHAIN_CONTRACT=0x...       # deployed PaperAuditRegistry
pip install 'paperaudit[chain]'              # web3 + eth-account
paperaudit check paper.pdf --publish-chain

# Verify a saved attestation is intact (tamper-evident), then submit it:
paperaudit chain paper.attestation.json --verify-only
paperaudit chain paper.attestation.json
```

The Solidity contract is in [`contracts/PaperAuditRegistry.sol`](contracts/PaperAuditRegistry.sol) (append-only, rejects duplicate attestations, emits a `PaperFlagged` event). The attestation builder is pure and unit-tested; the registry client degrades gracefully when web3 or the chain isn't configured.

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

### Web UI (upload a PDF in the browser)

PaperAudit ships a self-contained web front-end (FastAPI + a single-page UI) so
anyone can screen a paper without touching a terminal.

```bash
pip install -e ".[web]"
paperaudit serve                 # http://127.0.0.1:8000
```

Drag in a PDF, get the verdict, findings-by-category, the lead reviewer's plan,
and (optionally) a prepared on-chain attestation. The AI panel is **opt-in per
request**: a visitor pastes their *own* provider key, used for that one request
and never stored or logged — with no key the deterministic detectors still run.

**Deploy (Render / Railway).** The repo has a `Dockerfile` and `render.yaml`:
point Render at the repo (New → Blueprint, or a Docker Web Service) and it builds
and serves the app on a public URL. `$PORT` is honoured automatically; the free
tier handles the heavy wheels (PyMuPDF, OpenCV). The public demo runs
deterministic-only by default; set a provider key in the service env to offer a
server-side AI panel instead.

### Graceful degradation

PaperAudit is useful at every capability level:
- **No API key** → deterministic detectors + rule-based triage (still catches impossible statistics, image re-use, retracted citations).
- **No network** (`--offline`) → skips Crossref, everything else runs.
- **Full credentials** → the agent panel extends the findings and the adjudicator sets the tier.

### Provider-agnostic — Claude or DeepSeek

The agent panel is not locked to one vendor. Pick the provider with `--provider` (or `PAPERAUDIT_PROVIDER`) — reinforcing the point that an open-science tool should run on the cheapest capable model an under-resourced lab can afford.

```bash
# Anthropic Claude (default) — full panel incl. image-review vision agent
export ANTHROPIC_API_KEY=sk-ant-...
paperaudit check paper.pdf

# DeepSeek (OpenAI-compatible) — statistics + references + adjudicator
export DEEPSEEK_API_KEY=sk-...
paperaudit check paper.pdf --provider deepseek

# Any OpenAI-compatible endpoint
paperaudit check paper.pdf --provider openai --model gpt-4o        # OPENAI_API_KEY
paperaudit check paper.pdf --provider custom --base-url https://... --model your-model
```

| Provider | Vision (image-review agent) | Deterministic image detection | Default model |
|---|---|---|---|
| `anthropic` | ✅ yes | ✅ | `claude-opus-4-8` |
| `deepseek` | ❌ text-only — agent skipped | ✅ still runs | `deepseek-chat` |
| `openai` | ✅ (gpt-4o class) | ✅ | `gpt-4o` |

**DeepSeek notes.** The API is text-only, so the *image-review* agent (which judges whether a flagged duplicate is benign) is skipped — but the deterministic perceptual-hash detection that actually *finds* mirrored/reused figures uses no LLM and still runs. DeepSeek is migrating from `deepseek-chat` to `deepseek-v4-pro` / `deepseek-v4-flash`; if `deepseek-chat` is unavailable on your account, pass `--model deepseek-v4-pro`. Under DeepSeek the structured hand-offs use JSON mode rather than forced tool calls (more reliable there).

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
- `agents/` — the lead-reviewer orchestrator + specialist + adjudicator layer (swap in your own tools).
- `report/` — the `Finding`/`Report` schema, dedup, Markdown/JSON rendering.
- `chain/` — the on-chain attestation builder + registry client (pure/testable core).

## Tests

```bash
pip install -e ".[dev]"
pytest -q          # 39 tests: detectors, pipeline, agent tool-loop, lead planner, chain
```

The deterministic detectors are tested against known-answer cases (GRIM impossibility, p-value decision flips, mirrored-image detection, mocked-Crossref reference checks). The agent tool-loop is tested with a scripted fake client.

## Scope and honest limits

- PaperAudit checks **reported** statistics, **figure** re-use, and **citation** integrity. It **cannot validate raw data it never sees** — a clean report is not a clean bill of health.
- Agent findings are model judgements and can be wrong; they are labelled with lower confidence and must be independently verified.
- GRIM assumes integer-valued items; the tool says so in every GRIM finding.
- It is a **screening** tool. It rules items *in* for human review; it never rules misconduct *proven*.

## Models & providers

The agent panel runs on **Claude** (default, via the official Anthropic SDK — adaptive thinking, structured outputs, vision) or on any **OpenAI-compatible endpoint** such as **DeepSeek** (via the `openai` SDK — function calling, JSON mode). Select with `--provider` / `PAPERAUDIT_PROVIDER`; override the model with `--model` / `PAPERAUDIT_MODEL` and a custom endpoint with `--base-url`. Credentials resolve per provider: `ANTHROPIC_API_KEY` (or `ant auth login`) for Claude, `DEEPSEEK_API_KEY` for DeepSeek, `OPENAI_API_KEY` for OpenAI. See **Provider-agnostic** above for the capability matrix.

## License

MIT — see [LICENSE](LICENSE). Built for the GCC × ETH hackathon (Category 2: AI for Good / open science).
