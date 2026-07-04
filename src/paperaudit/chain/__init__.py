"""On-chain collection of flagged papers — see attestation.py and registry.py."""

from .attestation import build_attestation, content_hash, verify_attestation
from .registry import ChainConfig, prepared_call, publish

__all__ = [
    "build_attestation",
    "content_hash",
    "verify_attestation",
    "ChainConfig",
    "prepared_call",
    "publish",
]
