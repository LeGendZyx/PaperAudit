"""Exercise both provider backends' tool-loops without a live API, using
scripted fake clients. Backends are built via __new__ to bypass credential
resolution in __init__."""

from __future__ import annotations

from types import SimpleNamespace

from paperaudit.agents.backends import AnthropicBackend, LLMConfig, OpenAICompatBackend
from paperaudit.agents.specialists import _to_findings


def _ns(**kw):
    return SimpleNamespace(**kw)


# --------------------------------------------------------------------------- Anthropic

class _AnthropicMessages:
    def __init__(self, script):
        self._script = list(script)
        self.calls = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        return self._script.pop(0)


class _FakeAnthropic:
    def __init__(self, script):
        self.messages = _AnthropicMessages(script)


def _anthropic_backend(script):
    be = AnthropicBackend.__new__(AnthropicBackend)
    be.cfg = LLMConfig("anthropic", "claude-opus-4-8", True, None, "ANTHROPIC_API_KEY", 16000)
    be.client = _FakeAnthropic(script)
    return be


def test_anthropic_executes_tool_then_submits():
    turn1 = _ns(stop_reason="tool_use",
                content=[_ns(type="tool_use", id="t1", name="grim_check",
                             input={"mean": "3.33", "n": 20})])
    turn2 = _ns(stop_reason="tool_use",
                content=[_ns(type="tool_use", id="t2", name="submit_findings",
                             input={"findings": [{"title": "Impossible mean", "detail": "…",
                                                  "severity": "high", "confidence": "high",
                                                  "page": 2, "quote": "M = 3.33"}]})])
    be = _anthropic_backend([turn1, turn2])
    calls = {"grim": 0}

    def grim_handler(mean, n, n_items=1):
        calls["grim"] += 1
        return {"consistent": False}

    payload = be.run_specialist(
        system="sys", user_content="check",
        tools=[{"name": "grim_check", "description": "x", "input_schema": {"type": "object"}}],
        handlers={"grim_check": grim_handler})
    assert calls["grim"] == 1
    findings = _to_findings(payload, "agent:statistics", "statistics")
    assert findings[0].severity == "high"
    assert findings[0].evidence[0].page == 2


def test_anthropic_forces_submit_on_prose():
    prose = _ns(stop_reason="end_turn", content=[_ns(type="text", text="Looks clean.")])
    forced = _ns(stop_reason="tool_use",
                 content=[_ns(type="tool_use", id="s", name="submit_findings",
                              input={"findings": [], "summary": "clean"})])
    be = _anthropic_backend([prose, forced])
    payload = be.run_specialist(system="s", user_content="u", tools=[], handlers={})
    assert payload == {"findings": [], "summary": "clean"}
    assert be.client.messages.calls[1]["tool_choice"] == {"type": "tool", "name": "submit_findings"}


def test_anthropic_tool_error_reported_not_raised():
    turn1 = _ns(stop_reason="tool_use",
                content=[_ns(type="tool_use", id="t1", name="boom", input={})])
    turn2 = _ns(stop_reason="tool_use",
                content=[_ns(type="tool_use", id="t2", name="submit_findings",
                             input={"findings": []})])
    be = _anthropic_backend([turn1, turn2])

    def boom():
        raise ValueError("kaboom")

    payload = be.run_specialist(system="s", user_content="u",
                                tools=[{"name": "boom", "description": "x",
                                        "input_schema": {"type": "object"}}],
                                handlers={"boom": boom})
    assert payload == {"findings": []}
    tr = be.client.messages.calls[1]["messages"][-1]["content"][0]
    assert tr["is_error"] is True and "kaboom" in tr["content"]


# --------------------------------------------------------------------------- OpenAI-compatible

class _ToolCall:
    def __init__(self, id, name, arguments):
        self.id = id
        self.function = _ns(name=name, arguments=arguments)

    def model_dump(self):
        return {"id": self.id, "type": "function",
                "function": {"name": self.function.name, "arguments": self.function.arguments}}


class _Completions:
    def __init__(self, script):
        self._script = list(script)
        self.calls = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        msg = self._script.pop(0)
        return _ns(choices=[_ns(message=msg)])


class _FakeOpenAI:
    def __init__(self, script):
        self.chat = _ns(completions=_Completions(script))


def _openai_backend(script, vision=False):
    be = OpenAICompatBackend.__new__(OpenAICompatBackend)
    be.cfg = LLMConfig("deepseek", "deepseek-chat", vision, "https://api.deepseek.com",
                       "DEEPSEEK_API_KEY", 8000)
    import openai
    be._openai = openai
    be.client = _FakeOpenAI(script)
    return be


def test_openai_tool_loop_then_json_submit():
    # turn1: call grim tool; turn2: prose (no tool_calls) -> triggers JSON submit;
    # turn3: the JSON-mode response with the findings.
    turn1 = _ns(content=None, tool_calls=[_ToolCall("c1", "grim_check", '{"mean":"3.33","n":20}')])
    turn2 = _ns(content="Investigation complete.", tool_calls=None)
    turn3 = _ns(content='{"findings":[{"title":"Impossible mean","detail":"d",'
                        '"severity":"high","confidence":"high","page":2,"quote":"M=3.33"}],'
                        '"summary":"one"}', tool_calls=None)
    be = _openai_backend([turn1, turn2, turn3])
    calls = {"grim": 0}

    def grim_handler(mean, n, n_items=1):
        calls["grim"] += 1
        return {"consistent": False}

    payload = be.run_specialist(
        system="sys", user_content="check",
        tools=[{"name": "grim_check", "description": "x", "input_schema": {"type": "object"}}],
        handlers={"grim_check": grim_handler})
    assert calls["grim"] == 1
    findings = _to_findings(payload, "agent:statistics", "statistics")
    assert len(findings) == 1 and findings[0].severity == "high"
    # The final call must have requested JSON mode.
    assert be.client.chat.completions.calls[-1]["response_format"] == {"type": "json_object"}
    # The tool result must have been appended in OpenAI's role=tool shape.
    tool_msgs = [m for c in be.client.chat.completions.calls for m in c["messages"]
                 if m.get("role") == "tool"]
    assert tool_msgs and tool_msgs[0]["tool_call_id"] == "c1"


def test_openai_prose_only_immediate_json():
    turn1 = _ns(content="Nothing to add.", tool_calls=None)
    turn2 = _ns(content='{"findings":[],"summary":"clean"}', tool_calls=None)
    be = _openai_backend([turn1, turn2])
    payload = be.run_specialist(system="s", user_content="u", tools=[], handlers={})
    assert payload == {"findings": [], "summary": "clean"}


def test_openai_adjudicate_defaults_and_clamps():
    turn1 = _ns(content='{"executive_summary":"s"}', tool_calls=None)  # missing risk_tier
    be = _openai_backend([turn1])
    verdict = be.adjudicate(system="sys", user="findings...")
    assert verdict["risk_tier"] == "needs_review"  # defaulted
    assert verdict["recommended_actions"] == []
