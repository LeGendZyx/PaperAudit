"""Thin wrapper around the Anthropic SDK: manual tool-use loop with a
guaranteed structured hand-off via a forced `submit_findings` call.

The philosophy: agents *orchestrate and interpret*; arithmetic is done by
deterministic tools. Every specialist ends its run by calling submit_findings,
whose input is the structured result we consume.
"""

from __future__ import annotations

import json
import os
from typing import Any, Callable

import anthropic

DEFAULT_MODEL = os.environ.get("PAPERAUDIT_MODEL", "claude-opus-4-8")
MAX_TOKENS = 16000

SUBMIT_TOOL = "submit_findings"

FINDINGS_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "findings": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "detail": {"type": "string", "description": "What was checked, what was found, why it matters."},
                    "severity": {"type": "string", "enum": ["info", "low", "medium", "high"]},
                    "confidence": {"type": "string", "enum": ["high", "medium", "low"]},
                    "page": {"type": ["integer", "null"]},
                    "quote": {"type": ["string", "null"], "description": "Verbatim snippet from the paper this finding is anchored to."},
                    "recommendation": {"type": "string"},
                },
                "required": ["title", "detail", "severity", "confidence"],
            },
        },
        "summary": {"type": "string", "description": "One-paragraph reviewer summary."},
    },
    "required": ["findings"],
}

SUBMIT_TOOL_DEF = {
    "name": SUBMIT_TOOL,
    "description": (
        "Submit your final, consolidated review findings. Call this exactly once, "
        "when your investigation is complete. Do not re-report items the deterministic "
        "scan already flagged unless you add genuinely new information."
    ),
    "input_schema": FINDINGS_SCHEMA,
}


class LLMUnavailable(Exception):
    pass


def make_client() -> anthropic.Anthropic:
    # Resolves ANTHROPIC_API_KEY / ANTHROPIC_AUTH_TOKEN / `ant auth login` profile.
    return anthropic.Anthropic()


def run_specialist(
    client: anthropic.Anthropic,
    *,
    system: str,
    user_content: list[dict] | str,
    tools: list[dict],
    handlers: dict[str, Callable[..., Any]],
    model: str | None = None,
    max_turns: int = 12,
) -> dict | None:
    """Run one specialist agent. Returns the submit_findings input, or None."""
    model = model or DEFAULT_MODEL
    all_tools = tools + [SUBMIT_TOOL_DEF]
    messages: list[dict] = [{"role": "user", "content": user_content}]

    for _ in range(max_turns):
        resp = client.messages.create(
            model=model,
            max_tokens=MAX_TOKENS,
            thinking={"type": "adaptive"},
            system=system,
            tools=all_tools,
            messages=messages,
        )
        if resp.stop_reason == "pause_turn":
            messages.append({"role": "assistant", "content": resp.content})
            continue

        tool_uses = [b for b in resp.content if b.type == "tool_use"]
        for tu in tool_uses:
            if tu.name == SUBMIT_TOOL:
                return tu.input

        if resp.stop_reason != "tool_use" or not tool_uses:
            # Model answered in prose; force a structured submission.
            messages.append({"role": "assistant", "content": resp.content})
            messages.append({"role": "user", "content": "Submit your findings now via submit_findings."})
            return _force_submit(client, model, system, all_tools, messages)

        messages.append({"role": "assistant", "content": resp.content})
        results = []
        for tu in tool_uses:
            try:
                out = handlers[tu.name](**tu.input)
                content = json.dumps(out, ensure_ascii=False, default=str)
                results.append({"type": "tool_result", "tool_use_id": tu.id, "content": content})
            except Exception as exc:  # tool bug or bad args — let the model recover
                results.append({
                    "type": "tool_result",
                    "tool_use_id": tu.id,
                    "content": f"tool error: {exc}",
                    "is_error": True,
                })
        messages.append({"role": "user", "content": results})

    messages.append({"role": "user", "content": "You are out of investigation turns. Submit your findings now via submit_findings."})
    return _force_submit(client, model, system, all_tools, messages)


def _force_submit(client: anthropic.Anthropic, model: str, system: str,
                  tools: list[dict], messages: list[dict]) -> dict | None:
    # Forced tool_choice is incompatible with thinking, so omit thinking here.
    resp = client.messages.create(
        model=model,
        max_tokens=MAX_TOKENS,
        system=system,
        tools=tools,
        tool_choice={"type": "tool", "name": SUBMIT_TOOL},
        messages=messages,
    )
    for b in resp.content:
        if b.type == "tool_use" and b.name == SUBMIT_TOOL:
            return b.input
    return None
