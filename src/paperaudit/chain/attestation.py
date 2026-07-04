"""Build a privacy-preserving, on-chain-ready attestation from a Report.

The registry is a *collection of flagged papers*: an append-only, public ledger
that records when PaperAudit screening flagged a published paper. What matters
for that ledger is immutability and public verifiability — not putting the paper
(or the accusations) on chain. So the attestation is a compact fingerprint:

  * the paper's identity (its DOI, or the SHA-256 of the exact PDF screened),
  * the SHA-256 of the PDF bytes (so anyone with the file can prove it is the
    one that was screened),
  * the risk tier and a hash of the findings digest (so a full off-chain report
    can be proven to match this on-chain record, without revealing it),
  * the tool version and a UTC timestamp.

Only *flagged* papers (needs_review / high_concern) are collected; "clear"
screenings are never published. The attestation is deliberately not a verdict of
misconduct — it says "this file was flagged for human review at this time",
pointing to an off-chain evidence report by hash.

This module is pure (hashlib/json only) so it is fully unit-testable without a
chain, a network, or web3 installed.
"""

from __future__ import annotations

import datetime
import hashlib
import json

from .. import __version__
from ..report.model import Report

SCHEMA = "paperaudit/attestation/v1"

# On-chain tier codes. "clear" is intentionally absent — clear papers are not
# collected, so build_attestation returns None for them.
TIER_CODE = {"needs_review": 1, "high_concern": 2}


def _canonical(obj: dict) -> str:
    """Deterministic JSON: sorted keys, no whitespace, stable across runs/machines."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def content_hash(pdf_path: str) -> str:
    """SHA-256 (hex) of the exact PDF bytes that were screened."""
    h = hashlib.sha256()
    with open(pdf_path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def findings_hash(report: Report) -> str:
    """SHA-256 (hex) over a canonical digest of the findings, so a full off-chain
    report can later be proven to correspond to this on-chain record."""
    digest = [
        {
            "detector": f.detector,
            "category": f.category,
            "severity": f.severity,
            "confidence": f.confidence,
            "title": f.title,
        }
        for f in report.findings
    ]
    digest.sort(key=lambda d: (d["detector"], d["title"]))
    return _sha256_hex(_canonical({"findings": digest}).encode("utf-8"))


def build_attestation(
    report: Report,
    *,
    pdf_path: str | None = None,
    doi: str | None = None,
    uri: str = "",
    timestamp: str | None = None,
) -> dict | None:
    """Build the attestation dict for a flagged paper, or None if the paper is
    "clear"/unassessed (clear screenings are never collected on chain).

    `timestamp` may be pinned (ISO-8601) for reproducibility; otherwise now (UTC).
    The returned dict includes `attestation_hash`, the SHA-256 of the canonical
    attestation with that field omitted — a stable content address for the record.
    """
    if report.risk_tier not in TIER_CODE:
        return None

    path = pdf_path or report.paper_path
    chash = content_hash(path)
    ts = timestamp or datetime.datetime.now(datetime.timezone.utc).replace(
        microsecond=0).isoformat()

    att = {
        "schema": SCHEMA,
        "paper_id": doi.strip() if doi else f"sha256:{chash}",
        "title": report.title_guess,
        "content_hash": f"sha256:{chash}",
        "risk_tier": report.risk_tier,
        "tier_code": TIER_CODE[report.risk_tier],
        "findings_hash": f"sha256:{findings_hash(report)}",
        "severity_counts": report.counts(),
        "tool": "paperaudit",
        "tool_version": __version__,
        "timestamp": ts,
        "uri": uri,
    }
    att["attestation_hash"] = f"sha256:{_sha256_hex(_canonical(att).encode('utf-8'))}"
    return att


def verify_attestation(att: dict) -> dict:
    """Recompute the attestation hash and report whether it is internally intact.

    Returns {"ok": bool, "expected": ..., "found": ...}. This proves the record
    has not been tampered with; verifying it matches a specific PDF additionally
    requires re-running content_hash() on that file."""
    found = att.get("attestation_hash", "")
    body = {k: v for k, v in att.items() if k != "attestation_hash"}
    expected = f"sha256:{_sha256_hex(_canonical(body).encode('utf-8'))}"
    return {"ok": found == expected, "expected": expected, "found": found}
