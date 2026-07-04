"""Backward-compatibility shim.

The LLM plumbing moved to `backends.py` (provider-agnostic: Claude + DeepSeek /
OpenAI-compatible). This module re-exports the shared schema constants so older
imports keep working.
"""

from __future__ import annotations

from .backends import FINDINGS_SCHEMA, SUBMIT_TOOL, VERDICT_SCHEMA

__all__ = ["FINDINGS_SCHEMA", "SUBMIT_TOOL", "VERDICT_SCHEMA"]
