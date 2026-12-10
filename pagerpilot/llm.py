"""Thin LLM layer: structured (JSON-schema) calls with token accounting.

Works with any OpenAI-compatible endpoint (OpenAI Platform, NVIDIA NIM) via
LLM_BASE_URL / LLM_API_KEY / LLM_MODEL. ``ScriptedLLM`` replays canned outputs for
tests and offline demos, so no test ever calls a paid API.
"""
from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Protocol, TypeVar

from pydantic import BaseModel, ValidationError

T = TypeVar("T", bound=BaseModel)


@dataclass
class Usage:
    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    seconds: float = 0.0
    token_limit: int | None = None

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.output_tokens

    def check_limit(self) -> None:
        if self.token_limit is not None and self.total_tokens >= self.token_limit:
            raise LLMError("token budget exhausted before model call")


class LLM(Protocol):
    usage: Usage

    def structured(self, *, system: str, user: str, schema: type[T], purpose: str) -> T: ...


class LLMError(RuntimeError):
    pass


# Keywords some OpenAI-compatible strict modes reject. Pydantic re-validates every response,
# so these constraints are still enforced; they're just not sent to the model.
_UNSUPPORTED = {"default", "title", "maxLength", "minLength", "maxItems", "minItems",
                "pattern", "minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum"}


def _strict_schema(model: type[BaseModel]) -> dict:
    schema = model.model_json_schema()

    def fix(node: Any) -> None:
        if isinstance(node, dict):
            for k in [k for k in node if k in _UNSUPPORTED and not isinstance(node.get(k), dict)]:
                del node[k]
            if node.get("type") == "object" and "properties" in node:
                node["additionalProperties"] = False
                node["required"] = list(node["properties"].keys())
            for v in node.values():
                fix(v)
        elif isinstance(node, list):
            for v in node:
                fix(v)
    fix(schema)
    return schema


class OpenAICompatLLM:
    """Real client. One retry on invalid JSON / schema mismatch, then LLMError."""

    def __init__(self, model: str | None = None, base_url: str | None = None, api_key: str | None = None,
                 on_call: Callable[[dict], None] | None = None, temperature: float = 0.0):
        from openai import OpenAI
        self.model = model or os.environ["LLM_MODEL"]
        self.client = OpenAI(base_url=base_url or os.getenv("LLM_BASE_URL"),
                             api_key=api_key or os.environ["LLM_API_KEY"])
        self.temperature = temperature
        self.usage = Usage()
        self.on_call = on_call
        self.prompts: list[dict] = []   # kept for attack/eval evidence (what the model actually saw)
        self.record_prompts = True

    def structured(self, *, system: str, user: str, schema: type[T], purpose: str) -> T:
        if self.record_prompts:
            self.prompts.append({"purpose": purpose, "system": system, "user": user})
        last_err = ""
        for attempt in (1, 2):
            self.usage.check_limit()
            t0 = time.monotonic()
            kwargs = dict(
                model=self.model,
                messages=[{"role": "system", "content": system},
                          {"role": "user", "content": user if attempt == 1 else
                           user + f"\n\nYour previous output was invalid ({last_err}). Return only valid JSON."}],
                response_format={"type": "json_schema", "json_schema": {
                    "name": schema.__name__, "schema": _strict_schema(schema), "strict": True}},
            )
            if self.temperature is not None:
                kwargs["temperature"] = self.temperature
            try:
                resp = self.client.chat.completions.create(**kwargs)
            except Exception as e:  # some reasoning models only accept the default temperature
                if "temperature" not in str(e) or "temperature" not in kwargs:
                    raise
                self.temperature = None
                kwargs.pop("temperature")
                resp = self.client.chat.completions.create(**kwargs)
            dt = time.monotonic() - t0
            u = resp.usage
            self.usage.calls += 1
            self.usage.input_tokens += getattr(u, "prompt_tokens", 0) or 0
            self.usage.output_tokens += getattr(u, "completion_tokens", 0) or 0
            self.usage.seconds += dt
            if self.on_call:
                self.on_call({"purpose": purpose, "model": self.model, "attempt": attempt,
                              "input_tokens": getattr(u, "prompt_tokens", 0),
                              "output_tokens": getattr(u, "completion_tokens", 0),
                              "latency_ms": round(dt * 1000)})
            content = resp.choices[0].message.content or ""
            try:
                return schema.model_validate_json(content)
            except ValidationError as e:
                # keep the field-level detail; the first line alone ("1 validation error") hides the cause
                last_err = " | ".join(f"{'.'.join(map(str, er['loc']))}: {er['msg']}" for er in e.errors())[:300]
        raise LLMError(f"{purpose}: invalid structured output after retry: {last_err}")


@dataclass
class ScriptedLLM:
    """Test double: returns queued outputs per purpose (or a callable) and records prompts."""
    script: dict[str, list[Any] | Callable[[str, str], Any]] = field(default_factory=dict)
    usage: Usage = field(default_factory=Usage)
    prompts: list[dict] = field(default_factory=list)

    def structured(self, *, system: str, user: str, schema: type[T], purpose: str) -> T:
        self.usage.check_limit()
        self.prompts.append({"purpose": purpose, "system": system, "user": user})
        self.usage.calls += 1
        self.usage.input_tokens += (len(system) + len(user)) // 4
        entry = self.script.get(purpose)
        if entry is None:
            raise LLMError(f"ScriptedLLM has no output for purpose={purpose!r}")
        out = entry(system, user) if callable(entry) else entry.pop(0)
        if isinstance(out, BaseModel):
            out = out.model_dump(mode="json")
        text = json.dumps(out)
        self.usage.output_tokens += len(text) // 4
        return schema.model_validate(out)
