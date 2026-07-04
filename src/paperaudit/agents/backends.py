"""LLM provider abstraction.

PaperAudit's agent layer is provider-agnostic. Two backends are shipped:

  * AnthropicBackend      — Claude via the official SDK; supports vision, adaptive
                            thinking, and structured outputs.
  * OpenAICompatBackend   — any OpenAI-compatible endpoint (DeepSeek, OpenAI, …)
                            via the openai SDK. Tool loop uses function calling;
                            structured hand-offs use JSON mode.

A backend exposes three things the pipeline needs:
  - supports_vision   → whether the image-review agent can run
  - run_specialist()  → run one tool-using specialist, return its findings dict
  - adjudicate()      → return the panel verdict as a dict

Both backends consume the SAME provider-neutral tool definitions and user
content, so the specialists in specialists.py don't know which provider is live.
"""

from __future__ import annotations

import base64
import json
import os
from abc import ABC, abstractmethod
from dataclasses import dataclass

# ----------------------------------------------------------------------------- schema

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
                    "detail": {"type": "string",
                               "description": "What was checked, what was found, why it matters."},
                    "severity": {"type": "string", "enum": ["info", "low", "medium", "high"]},
                    "confidence": {"type": "string", "enum": ["high", "medium", "low"]},
                    "page": {"type": ["integer", "null"]},
                    "quote": {"type": ["string", "null"],
                              "description": "Verbatim snippet from the paper."},
                    "recommendation": {"type": "string"},
                },
                "required": ["title", "detail", "severity", "confidence"],
            },
        },
        "summary": {"type": "string", "description": "One-paragraph reviewer summary."},
    },
    "required": ["findings"],
}

VERDICT_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "risk_tier": {"type": "string", "enum": ["clear", "needs_review", "high_concern"]},
        "executive_summary": {"type": "string"},
        "rationale": {"type": "string"},
        "recommended_actions": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["risk_tier", "executive_summary", "rationale", "recommended_actions"],
    "additionalProperties": False,
}

# The lead reviewer's investigation plan: which specialists to convene and why.
PLAN_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "convene": {
            "type": "array",
            "items": {"type": "string", "enum": ["statistics", "image", "references"]},
            "description": "The specialists worth spending agent effort on for THIS paper.",
        },
        "rationale": {"type": "string",
                      "description": "Why these specialists and not the others."},
        "priorities": {"type": "string",
                       "description": "What each convened specialist should focus on."},
    },
    "required": ["convene", "rationale"],
    "additionalProperties": False,
}

_SPECIALISTS = ("statistics", "image", "references")

# Neutral content: a str, or a list of {"type":"text","text":...} /
# {"type":"image","png": <bytes>} parts. Backends render to their own wire format.
Content = "str | list[dict]"


class BackendUnavailable(Exception):
    """Raised by probe()/run when the provider can't be used. `.reason` in
    {'auth','network','other'} drives the message the pipeline shows."""

    def __init__(self, message: str, reason: str = "other"):
        super().__init__(message)
        self.reason = reason


# ----------------------------------------------------------------------------- config

@dataclass
class LLMConfig:
    provider: str          # "anthropic" | "deepseek" | "openai"
    model: str
    supports_vision: bool
    base_url: str | None = None
    api_key_env: str = "ANTHROPIC_API_KEY"
    max_tokens: int = 16000
    api_key: str | None = None  # runtime override (e.g. a key entered in the web UI);
    #                             when None the backend falls back to api_key_env.


_PRESETS: dict[str, LLMConfig] = {
    "anthropic": LLMConfig("anthropic", "claude-opus-4-8", True,
                           None, "ANTHROPIC_API_KEY", 16000),
    # DeepSeek is text-only (no vision → image-review agent is skipped). Default
    # model is `deepseek-chat`: it's the model DeepSeek's function-calling guide
    # uses, so tool calling is confirmed to work. DeepSeek is migrating to
    # `deepseek-v4-pro` / `deepseek-v4-flash`; override with --model / PAPERAUDIT_MODEL
    # once you've confirmed tool-calling support on your account.
    "deepseek": LLMConfig("deepseek", "deepseek-chat", False,
                          "https://api.deepseek.com", "DEEPSEEK_API_KEY", 8000),
    "openai": LLMConfig("openai", "gpt-4o", True,
                        None, "OPENAI_API_KEY", 16000),
}


def resolve_config(provider: str | None = None, model: str | None = None,
                   base_url: str | None = None, api_key: str | None = None) -> LLMConfig:
    provider = (provider or os.environ.get("PAPERAUDIT_PROVIDER") or "anthropic").lower()
    if provider not in _PRESETS:
        # Treat unknown as a generic OpenAI-compatible endpoint; vision off by default.
        cfg = LLMConfig(provider, model or os.environ.get("PAPERAUDIT_MODEL", "unknown"),
                        _envflag("PAPERAUDIT_VISION"), base_url or os.environ.get("PAPERAUDIT_BASE_URL"),
                        os.environ.get("PAPERAUDIT_API_KEY_ENV", "PAPERAUDIT_API_KEY"),
                        int(os.environ.get("PAPERAUDIT_MAX_TOKENS", "8000")),
                        api_key=api_key or None)
        return cfg
    cfg = _PRESETS[provider]
    return LLMConfig(
        provider=cfg.provider,
        model=model or os.environ.get("PAPERAUDIT_MODEL") or cfg.model,
        supports_vision=cfg.supports_vision,
        base_url=base_url or os.environ.get("PAPERAUDIT_BASE_URL") or cfg.base_url,
        api_key_env=cfg.api_key_env,
        max_tokens=cfg.max_tokens,
        api_key=api_key or None,
    )


def _envflag(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in ("1", "true", "yes", "on")


# ----------------------------------------------------------------------------- base

class Backend(ABC):
    def __init__(self, cfg: LLMConfig):
        self.cfg = cfg

    @property
    def name(self) -> str:
        return f"{self.cfg.provider}:{self.cfg.model}"

    @property
    def supports_vision(self) -> bool:
        return self.cfg.supports_vision

    @abstractmethod
    def probe(self) -> None:
        """Cheap auth/connectivity check. Raise BackendUnavailable on failure."""

    @abstractmethod
    def run_specialist(self, *, system: str, user_content, tools: list[dict],
                       handlers: dict, max_turns: int = 12) -> dict | None:
        ...

    @abstractmethod
    def adjudicate(self, *, system: str, user: str) -> dict:
        ...

    @abstractmethod
    def plan(self, *, system: str, user: str) -> dict:
        """Return the lead reviewer's plan dict (see PLAN_SCHEMA)."""


def build_backend(cfg: LLMConfig) -> Backend:
    if cfg.provider == "anthropic":
        return AnthropicBackend(cfg)
    return OpenAICompatBackend(cfg)


# ----------------------------------------------------------------------------- anthropic

class AnthropicBackend(Backend):
    def __init__(self, cfg: LLMConfig):
        super().__init__(cfg)
        import anthropic
        self._anthropic = anthropic
        self.client = (anthropic.Anthropic(api_key=cfg.api_key)
                       if cfg.api_key else anthropic.Anthropic())

    def probe(self) -> None:
        import anthropic
        try:
            self.client.messages.count_tokens(
                model=self.cfg.model,
                messages=[{"role": "user", "content": "ping"}])
        except anthropic.APIConnectionError as exc:
            raise BackendUnavailable(str(exc), "network") from exc
        except anthropic.AuthenticationError as exc:
            raise BackendUnavailable(str(exc), "auth") from exc
        except Exception as exc:
            raise BackendUnavailable(str(exc), "auth") from exc

    def _render(self, user_content):
        if isinstance(user_content, str):
            return user_content
        blocks = []
        for part in user_content:
            if part["type"] == "text":
                blocks.append({"type": "text", "text": part["text"]})
            elif part["type"] == "image":
                blocks.append({"type": "image", "source": {
                    "type": "base64", "media_type": "image/png",
                    "data": base64.standard_b64encode(part["png"]).decode("ascii")}})
        return blocks

    def _tools(self, tools: list[dict]) -> list[dict]:
        submit = {"name": SUBMIT_TOOL,
                  "description": ("Submit your final consolidated findings. Call exactly once "
                                  "when your investigation is complete."),
                  "input_schema": FINDINGS_SCHEMA}
        return tools + [submit]

    def run_specialist(self, *, system, user_content, tools, handlers, max_turns=12):
        all_tools = self._tools(tools)
        messages = [{"role": "user", "content": self._render(user_content)}]
        for _ in range(max_turns):
            resp = self.client.messages.create(
                model=self.cfg.model, max_tokens=self.cfg.max_tokens,
                thinking={"type": "adaptive"}, system=system,
                tools=all_tools, messages=messages)
            if resp.stop_reason == "pause_turn":
                messages.append({"role": "assistant", "content": resp.content})
                continue
            tool_uses = [b for b in resp.content if b.type == "tool_use"]
            for tu in tool_uses:
                if tu.name == SUBMIT_TOOL:
                    return tu.input
            if resp.stop_reason != "tool_use" or not tool_uses:
                messages.append({"role": "assistant", "content": resp.content})
                messages.append({"role": "user",
                                 "content": "Submit your findings now via submit_findings."})
                return self._force_submit(system, all_tools, messages)
            messages.append({"role": "assistant", "content": resp.content})
            results = []
            for tu in tool_uses:
                try:
                    out = handlers[tu.name](**tu.input)
                    results.append({"type": "tool_result", "tool_use_id": tu.id,
                                    "content": json.dumps(out, ensure_ascii=False, default=str)})
                except Exception as exc:
                    results.append({"type": "tool_result", "tool_use_id": tu.id,
                                    "content": f"tool error: {exc}", "is_error": True})
            messages.append({"role": "user", "content": results})
        messages.append({"role": "user",
                         "content": "Out of turns. Submit your findings now via submit_findings."})
        return self._force_submit(system, all_tools, messages)

    def _force_submit(self, system, tools, messages):
        resp = self.client.messages.create(
            model=self.cfg.model, max_tokens=self.cfg.max_tokens, system=system,
            tools=tools, tool_choice={"type": "tool", "name": SUBMIT_TOOL}, messages=messages)
        for b in resp.content:
            if b.type == "tool_use" and b.name == SUBMIT_TOOL:
                return b.input
        return None

    def adjudicate(self, *, system, user):
        resp = self.client.messages.create(
            model=self.cfg.model, max_tokens=self.cfg.max_tokens,
            thinking={"type": "adaptive"}, system=system,
            output_config={"format": {"type": "json_schema", "schema": VERDICT_SCHEMA}},
            messages=[{"role": "user", "content": user}])
        text = next((b.text for b in resp.content if b.type == "text"), "")
        return json.loads(text)

    def plan(self, *, system, user):
        resp = self.client.messages.create(
            model=self.cfg.model, max_tokens=2000,
            thinking={"type": "adaptive"}, system=system,
            output_config={"format": {"type": "json_schema", "schema": PLAN_SCHEMA}},
            messages=[{"role": "user", "content": user}])
        text = next((b.text for b in resp.content if b.type == "text"), "")
        return _clean_plan(json.loads(text))


def _clean_plan(data: dict) -> dict:
    convene = [s for s in (data.get("convene") or []) if s in _SPECIALISTS]
    if not convene:  # never let a malformed plan silence the whole panel
        convene = list(_SPECIALISTS)
    return {"convene": convene, "rationale": data.get("rationale", ""),
            "priorities": data.get("priorities", "")}


# ----------------------------------------------------------------------------- openai-compatible

class OpenAICompatBackend(Backend):
    """DeepSeek / OpenAI / any OpenAI-compatible endpoint.

    Tool loop uses OpenAI function calling; the structured hand-off (findings,
    verdict) uses JSON mode rather than a forced tool call, which is the more
    reliable path on DeepSeek.
    """

    def __init__(self, cfg: LLMConfig):
        super().__init__(cfg)
        import openai
        self._openai = openai
        key = cfg.api_key or os.environ.get(cfg.api_key_env)
        if not key:
            raise BackendUnavailable(
                f"no API key: set {cfg.api_key_env} for provider '{cfg.provider}'.", "auth")
        self.client = openai.OpenAI(api_key=key, base_url=cfg.base_url)

    def probe(self) -> None:
        openai = self._openai
        try:
            self.client.chat.completions.create(
                model=self.cfg.model, max_tokens=1,
                messages=[{"role": "user", "content": "ping"}])
        except openai.APIConnectionError as exc:
            raise BackendUnavailable(str(exc), "network") from exc
        except openai.AuthenticationError as exc:
            raise BackendUnavailable(str(exc), "auth") from exc
        except Exception as exc:
            raise BackendUnavailable(str(exc), "other") from exc

    def _render(self, user_content):
        if isinstance(user_content, str):
            return user_content
        parts = []
        for part in user_content:
            if part["type"] == "text":
                parts.append({"type": "text", "text": part["text"]})
            elif part["type"] == "image" and self.supports_vision:
                b64 = base64.standard_b64encode(part["png"]).decode("ascii")
                parts.append({"type": "image_url",
                              "image_url": {"url": f"data:image/png;base64,{b64}"}})
        return parts

    def _tools(self, tools: list[dict]) -> list[dict]:
        return [{"type": "function", "function": {
            "name": t["name"], "description": t["description"],
            "parameters": t["input_schema"]}} for t in tools]

    def run_specialist(self, *, system, user_content, tools, handlers, max_turns=12):
        oai_tools = self._tools(tools) if tools else None
        messages = [{"role": "system", "content": system},
                    {"role": "user", "content": self._render(user_content)}]
        for _ in range(max_turns):
            kwargs = dict(model=self.cfg.model, max_tokens=self.cfg.max_tokens, messages=messages)
            if oai_tools:
                kwargs["tools"] = oai_tools
                kwargs["tool_choice"] = "auto"
            resp = self.client.chat.completions.create(**kwargs)
            msg = resp.choices[0].message
            if not msg.tool_calls:
                # Model answered in prose — ask once for the structured JSON.
                return self._json_submit(messages, msg.content or "")
            messages.append({"role": "assistant", "content": msg.content or "",
                             "tool_calls": [tc.model_dump() for tc in msg.tool_calls]})
            for tc in msg.tool_calls:
                name = tc.function.name
                try:
                    args = json.loads(tc.function.arguments or "{}")
                except json.JSONDecodeError:
                    args = {}
                if name == SUBMIT_TOOL:
                    return args
                try:
                    out = handlers[name](**args)
                    content = json.dumps(out, ensure_ascii=False, default=str)
                except Exception as exc:
                    content = f"tool error: {exc}"
                messages.append({"role": "tool", "tool_call_id": tc.id, "content": content})
        return self._json_submit(messages, "")

    def _json_submit(self, messages, last_text):
        instruction = (
            "Now output ONLY a JSON object with keys 'findings' (an array of objects, each with "
            "title, detail, severity in [info,low,medium,high], confidence in [high,medium,low], "
            "and optional page/quote/recommendation) and 'summary' (string). If nothing new was "
            "found, return an empty findings array. Respond with json only.")
        convo = messages + [{"role": "user", "content": instruction}]
        try:
            resp = self.client.chat.completions.create(
                model=self.cfg.model, max_tokens=self.cfg.max_tokens,
                messages=convo, response_format={"type": "json_object"})
            return json.loads(resp.choices[0].message.content or "{}")
        except Exception:
            return {"findings": [], "summary": last_text[:500]}

    def adjudicate(self, *, system, user):
        instruction = (
            user + "\n\nRespond with a JSON object (json only) with keys: risk_tier "
            "(one of 'clear','needs_review','high_concern'), executive_summary (string), "
            "rationale (string), recommended_actions (array of strings).")
        resp = self.client.chat.completions.create(
            model=self.cfg.model, max_tokens=self.cfg.max_tokens,
            messages=[{"role": "system", "content": system},
                      {"role": "user", "content": instruction}],
            response_format={"type": "json_object"})
        data = json.loads(resp.choices[0].message.content or "{}")
        data.setdefault("risk_tier", "needs_review")
        data.setdefault("executive_summary", "")
        data.setdefault("rationale", "")
        data.setdefault("recommended_actions", [])
        if data["risk_tier"] not in ("clear", "needs_review", "high_concern"):
            data["risk_tier"] = "needs_review"
        return data

    def plan(self, *, system, user):
        instruction = (
            user + "\n\nRespond with a JSON object (json only) with keys: convene "
            "(array; any of 'statistics','image','references' — the specialists worth "
            "convening for THIS paper), rationale (string), priorities (string).")
        resp = self.client.chat.completions.create(
            model=self.cfg.model, max_tokens=2000,
            messages=[{"role": "system", "content": system},
                      {"role": "user", "content": instruction}],
            response_format={"type": "json_object"})
        return _clean_plan(json.loads(resp.choices[0].message.content or "{}"))
