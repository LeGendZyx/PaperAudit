"""Attestation building/verification is pure and fully testable without a chain."""

from __future__ import annotations

import pathlib

from paperaudit.chain.attestation import (
    build_attestation,
    content_hash,
    verify_attestation,
)
from paperaudit.chain.registry import ChainConfig, prepared_call, publish
from paperaudit.report.model import Evidence, Finding, Report


def _pdf(tmp_path: pathlib.Path) -> str:
    p = tmp_path / "paper.pdf"
    p.write_bytes(b"%PDF-1.4 fake bytes for hashing\n")
    return str(p)


def _report(tmp_path, tier="high_concern") -> Report:
    r = Report(paper_path=_pdf(tmp_path), title_guess="A Study", n_pages=3)
    r.risk_tier = tier
    r.findings = [Finding(detector="grim", category="statistics", severity="high",
                          confidence="certain", title="Impossible mean", detail="…",
                          evidence=[Evidence(kind="computation", description="x")])]
    return r


def test_clear_paper_is_not_collected(tmp_path):
    assert build_attestation(_report(tmp_path, tier="clear")) is None
    assert build_attestation(_report(tmp_path, tier="not_assessed")) is None


def test_attestation_is_deterministic_and_verifiable(tmp_path):
    r = _report(tmp_path)
    ts = "2026-07-04T00:00:00+00:00"
    a1 = build_attestation(r, timestamp=ts)
    a2 = build_attestation(r, timestamp=ts)
    assert a1 == a2  # pinned timestamp → identical content address
    assert a1["tier_code"] == 2
    assert a1["content_hash"] == f"sha256:{content_hash(r.paper_path)}"
    assert verify_attestation(a1)["ok"] is True


def test_tampering_breaks_verification(tmp_path):
    a = build_attestation(_report(tmp_path), timestamp="2026-07-04T00:00:00+00:00")
    a["risk_tier"] = "needs_review"  # flip a field without recomputing the hash
    assert verify_attestation(a)["ok"] is False


def test_doi_used_as_paper_id_when_given(tmp_path):
    a = build_attestation(_report(tmp_path), doi="10.1234/abcd", timestamp="2026-07-04T00:00:00+00:00")
    assert a["paper_id"] == "10.1234/abcd"


def test_prepared_call_maps_to_bytes32_hex(tmp_path):
    a = build_attestation(_report(tmp_path), timestamp="2026-07-04T00:00:00+00:00")
    call = prepared_call(a)
    assert call["args"]["tier"] == 2
    assert call["args"]["attestationHash"].startswith("0x")
    assert len(call["args"]["attestationHash"]) == 66  # 0x + 64 hex


def test_publish_degrades_when_unconfigured(tmp_path):
    a = build_attestation(_report(tmp_path), timestamp="2026-07-04T00:00:00+00:00")
    receipt = publish(a, cfg=None)  # no chain configured
    assert receipt["submitted"] is False
    assert "prepared_call" in receipt


def test_chainconfig_from_env(monkeypatch):
    monkeypatch.delenv("PAPERAUDIT_CHAIN_RPC", raising=False)
    assert ChainConfig.from_env() is None
    monkeypatch.setenv("PAPERAUDIT_CHAIN_RPC", "http://localhost:8545")
    monkeypatch.setenv("PAPERAUDIT_CHAIN_KEY", "0x" + "11" * 32)
    monkeypatch.setenv("PAPERAUDIT_CHAIN_CONTRACT", "0x" + "22" * 20)
    cfg = ChainConfig.from_env()
    assert cfg and cfg.rpc_url.endswith("8545")
