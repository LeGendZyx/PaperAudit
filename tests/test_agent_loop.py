"""Exercise the specialist tool-loop and findings conversion without a live API,
using a scripted fake Anthropic client."""

from __future__ import annotations

from types import SimpleNamespace

from paperaudit.agents.client import run_specialist
from paperaudit.agents.specialists import _to_findings


def _block(**kw):
    return SimpleNamespace(**kw)


class FakeMessages:
    def __init__(self, script):
        self._script = list(script)
        self.calls = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        return self._script.pop(0)


class FakeClient:
    def __init__(self, script):
        self.messages = FakeMessages(script)


def test_run_specialist_executes_tool_then_submits():
    # Turn 1: model calls grim_check. Turn 2: model calls submit_findings.
    turn1 = _block(
        stop_reason="tool_use",
        content=[_block(type="tool_use", id="t1", name="grim_check",
                        input={"mean": "3.33", "n": 20})],
    )
    turn2 = _block(
        stop_reason="tool_use",
        content=[_block(type="tool_use", id="t2", name="submit_findings",
                        input={"findings": [{
                            "title": "Impossible mean", "detail": "…",
                            "severity": "high", "confidence": "high",
                            "page": 2, "quote": "M = 3.33"}],
                            "summary": "one issue"})],
    )
    client = FakeClient([turn1, turn2])

    calls = {"grim": 0}

    def grim_handler(mean, n, n_items=1):
        calls["grim"] += 1
        return {"consistent": False}

    payload = run_specialist(
        client,
        system="sys",
        user_content="check this",
        tools=[{"name": "grim_check", "description": "x", "input_schema": {"type": "object"}}],
        handlers={"grim_check": grim_handler},
    )
    assert calls["grim"] == 1
    assert payload["findings"][0]["title"] == "Impossible mean"

    findings = _to_findings(payload, "agent:statistics", "statistics")
    assert len(findings) == 1
    assert findings[0].severity == "high"
    assert findings[0].evidence[0].page == 2
    assert findings[0].evidence[0].quote == "M = 3.33"


def test_run_specialist_forces_submit_when_model_answers_prose():
    # Model replies in prose (no tool_use) -> loop must force a submit_findings call.
    prose = _block(stop_reason="end_turn",
                   content=[_block(type="text", text="Looks clean to me.")])
    forced = _block(
        stop_reason="tool_use",
        content=[_block(type="tool_use", id="s", name="submit_findings",
                        input={"findings": [], "summary": "clean"})],
    )
    client = FakeClient([prose, forced])
    payload = run_specialist(client, system="s", user_content="u", tools=[], handlers={})
    assert payload == {"findings": [], "summary": "clean"}
    # Second call must be the forced tool_choice submission.
    assert client.messages.calls[1]["tool_choice"] == {"type": "tool", "name": "submit_findings"}


def test_tool_error_is_reported_not_raised():
    turn1 = _block(stop_reason="tool_use",
                   content=[_block(type="tool_use", id="t1", name="boom", input={})])
    turn2 = _block(stop_reason="tool_use",
                   content=[_block(type="tool_use", id="t2", name="submit_findings",
                                   input={"findings": []})])
    client = FakeClient([turn1, turn2])

    def boom():
        raise ValueError("kaboom")

    payload = run_specialist(client, system="s", user_content="u",
                             tools=[{"name": "boom", "description": "x",
                                     "input_schema": {"type": "object"}}],
                             handlers={"boom": boom})
    assert payload == {"findings": []}
    # The error was fed back as a tool_result with is_error, not raised.
    tool_result_msg = client.messages.calls[1]["messages"][-1]["content"][0]
    assert tool_result_msg["is_error"] is True
    assert "kaboom" in tool_result_msg["content"]
