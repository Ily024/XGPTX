"""Model catalog and capability registry.

The gateway never trusts a model name or a marketing description.  Hard
constraints (context window, output budget, modalities, tool support) come from
the provider's live metadata.  Quality claims (Persian, coding, JSON, tools)
are added only after the model has actually produced a valid result in a
capability probe.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

TEXT_TASKS = ("chat", "analysis", "code", "summarization", "persian")
TASK_ALIASES = {
    "conversation": "chat",
    "general": "chat",
    "reasoning": "analysis",
    "architecture": "analysis",
    "long_context": "long_context",
    "structured": "json",
    "tool_calls": "tools",
}


def _as_int(value: object, default: int = 0) -> int:
    try:
        return int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return default


def _zero_price(value: object) -> bool:
    try:
        return float(value) == 0.0  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return False


def is_free_model(meta: dict[str, Any]) -> bool:
    """Free only when the live metadata says so; unknown pricing is not free.

    ``isFree`` is authoritative when present.  Some gateways expose paid audio
    or preview models with zero prompt/completion prices plus an explicit
    ``isFree: false``; those must never be auto-routed as free.
    """

    if isinstance(meta.get("isFree"), bool):
        return meta["isFree"]
    pricing = meta.get("pricing")
    if not isinstance(pricing, dict):
        return False
    return _zero_price(pricing.get("prompt")) and _zero_price(pricing.get("completion"))


def _modalities(meta: dict[str, Any], key: str) -> tuple[str, ...]:
    architecture = meta.get("architecture")
    if not isinstance(architecture, dict):
        return ()
    values = architecture.get(key)
    if not isinstance(values, list):
        return ()
    return tuple(str(value) for value in values if isinstance(value, str))


def _supported_parameters(meta: dict[str, Any]) -> frozenset[str]:
    values = meta.get("supported_parameters")
    if not isinstance(values, list):
        return frozenset()
    return frozenset(str(value) for value in values if isinstance(value, str))


@dataclass(slots=True)
class ModelDescriptor:
    route_key: str
    provider_id: str
    model_id: str
    name: str
    description: str = ""
    context_length: int = 0
    max_output_tokens: int = 0
    input_modalities: tuple[str, ...] = ("text",)
    output_modalities: tuple[str, ...] = ("text",)
    supports_tools: bool = False
    supports_json: bool = False
    supports_reasoning: bool = False
    is_free: bool = False
    may_train_on_prompts: bool = False
    pricing: dict[str, Any] = field(default_factory=dict)
    provider_priority: int = 100
    tasks: tuple[str, ...] = TEXT_TASKS
    verified: dict[str, Any] = field(default_factory=dict)
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def text_output(self) -> bool:
        return "text" in self.output_modalities or not self.output_modalities

    @property
    def vision_input(self) -> bool:
        return "image" in self.input_modalities

    def supports(self, task_kind: str) -> bool:
        task = TASK_ALIASES.get(task_kind, task_kind)
        if task == "tools":
            return self.supports_tools
        if task == "json":
            return self.supports_json
        if task == "vision":
            return self.vision_input
        if task == "long_context":
            return self.context_length >= 100_000
        if task in TEXT_TASKS:
            return self.text_output
        return self.text_output

    def public_dict(self) -> dict[str, Any]:
        return {
            "route_key": self.route_key,
            "provider_id": self.provider_id,
            "model_id": self.model_id,
            "name": self.name,
            "description": self.description[:500],
            "context_length": self.context_length,
            "max_output_tokens": self.max_output_tokens,
            "input_modalities": list(self.input_modalities),
            "output_modalities": list(self.output_modalities),
            "supports_tools": self.supports_tools,
            "supports_json": self.supports_json,
            "supports_reasoning": self.supports_reasoning,
            "is_free": self.is_free,
            "may_train_on_prompts": self.may_train_on_prompts,
            "pricing": self.pricing,
            "tasks": list(self.tasks),
            "verified": dict(self.verified),
            "priority": self.provider_priority,
        }


def descriptor_from_metadata(
    provider_id: str,
    model_id: str,
    meta: dict[str, Any] | None,
    *,
    provider_priority: int = 100,
    configured_tasks: tuple[str, ...] = (),
) -> ModelDescriptor:
    meta = meta or {}
    top_provider = meta.get("top_provider") if isinstance(meta.get("top_provider"), dict) else {}
    context_length = _as_int(
        meta.get("context_length") or top_provider.get("context_length") or 0
    )
    max_output = _as_int(
        top_provider.get("max_completion_tokens")
        or meta.get("max_completion_tokens")
        or 0
    )
    input_modalities = _modalities(meta, "input_modalities") or ("text",)
    output_modalities = _modalities(meta, "output_modalities") or ("text",)
    parameters = _supported_parameters(meta)
    supports_tools = "tools" in parameters
    supports_json = bool(
        parameters
        & {
            "response_format",
            "structured_outputs",
            "json_mode",
            "json_schema",
        }
    )
    supports_reasoning = "reasoning" in parameters or "include_reasoning" in parameters
    is_free = is_free_model(meta)
    tasks: set[str] = set(TEXT_TASKS)
    if supports_tools:
        tasks.add("tools")
    if supports_json:
        tasks.add("json")
    if context_length >= 100_000:
        tasks.add("long_context")
    if "image" in input_modalities:
        tasks.add("vision")
    if supports_reasoning:
        tasks.add("reasoning")
    tasks.update(configured_tasks)
    return ModelDescriptor(
        route_key=f"{provider_id}::{model_id}",
        provider_id=provider_id,
        model_id=model_id,
        name=str(meta.get("name") or model_id)[:160],
        description=str(meta.get("description") or "")[:1_000],
        context_length=context_length,
        max_output_tokens=max_output,
        input_modalities=input_modalities,
        output_modalities=output_modalities,
        supports_tools=supports_tools,
        supports_json=supports_json,
        supports_reasoning=supports_reasoning,
        is_free=is_free,
        may_train_on_prompts=bool(meta.get("mayTrainOnYourPrompts")),
        pricing=meta.get("pricing") if isinstance(meta.get("pricing"), dict) else {},
        provider_priority=provider_priority,
        tasks=tuple(sorted(tasks)),
        metadata={
            "auto_routing": meta.get("autoRouting"),
            "supported_parameters": sorted(parameters),
        },
    )


def descriptor_from_config(
    provider_id: str,
    model_id: str,
    *,
    name: str,
    provider_priority: int,
    tasks: tuple[str, ...],
    cost_class: str,
) -> ModelDescriptor:
    return ModelDescriptor(
        route_key=f"{provider_id}::{model_id}",
        provider_id=provider_id,
        model_id=model_id,
        name=name,
        is_free=cost_class == "free",
        provider_priority=provider_priority,
        tasks=tuple(sorted(set(tasks) | set(TEXT_TASKS))),
    )


def task_requirements(task_kind: str) -> frozenset[str]:
    task = TASK_ALIASES.get(task_kind, task_kind)
    if task == "tools":
        return frozenset({"tools"})
    if task == "json":
        return frozenset({"json"})
    if task == "vision":
        return frozenset({"vision"})
    if task == "long_context":
        return frozenset({"long_context"})
    return frozenset()


# Curated family ranking hints.  These are a *tie-breaker only*: they never
# decide whether a model is free, advertised, or eligible, and they are far
# smaller than the +50 awarded by a real successful inference probe.  Their job
# is to order already-responsive free routes so that the strongest available
# families (Claude, Gemini, DeepSeek, GPT) come first instead of an arbitrary
# catalog order.
_FAMILY_HINTS: tuple[tuple[str, float], ...] = (
    ("claude-opus", 16.0),
    ("claude-sonnet", 15.0),
    ("claude-haiku", 12.0),
    ("claude", 13.0),
    ("gemini-3", 14.0),
    ("gemini-2.5-pro", 14.0),
    ("gemini", 11.0),
    ("gpt-5", 13.0),
    ("gpt-4.1", 11.0),
    ("gpt-4", 9.0),
    ("deepseek", 12.0),
    ("qwen", 8.0),
    ("kimi", 7.0),
    ("glm", 7.0),
    ("mistral", 6.0),
    ("llama", 5.0),
)


def family_ranking_hint(model_id: str) -> float:
    """Return a small, name-based ordering hint (never a capability claim)."""

    lowered = (model_id or "").casefold()
    for needle, bonus in _FAMILY_HINTS:
        if needle in lowered:
            return bonus
    return 0.0


def score_descriptor(
    descriptor: ModelDescriptor,
    *,
    task_kind: str,
    language: str,
    needs: frozenset[str] = frozenset(),
    latency_ms: float | None = None,
    failures: int = 0,
) -> float:
    """Deterministic, evidence-aware score. Higher is better."""

    score = 1_000.0 - descriptor.provider_priority
    score += family_ranking_hint(descriptor.model_id)
    if descriptor.is_free:
        score += 40.0
    else:
        score -= 30.0
    if descriptor.may_train_on_prompts:
        # Auto Free explicitly says prompts may be logged and used upstream.
        score -= 70.0
    if descriptor.context_length >= 1_000_000:
        score += 12.0
    elif descriptor.context_length >= 200_000:
        score += 6.0
    if descriptor.supports_tools:
        score += 8.0
    if descriptor.supports_json:
        score += 6.0
    if descriptor.vision_input:
        score += 6.0
    if latency_ms:
        score -= min(latency_ms / 1_000.0, 18.0)
    score -= min(failures * 6.0, 30.0)

    verified = descriptor.verified
    if verified.get("inference") is True:
        score += 50.0
    elif failures == 0 and latency_ms is None:
        # A catalog entry is not evidence of usable inference.
        score -= 15.0
    if language == "fa":
        if verified.get("persian") is True:
            score += 18.0
        elif verified.get("persian") is False:
            score -= 25.0
    for capability in needs:
        if verified.get(capability) is True:
            score += 15.0
        elif verified.get(capability) is False:
            score -= 20.0
    if task_kind in {"code", "analysis", "json", "tools"}:
        if verified.get(task_kind) is True:
            score += 15.0
        elif verified.get(task_kind) is False:
            score -= 20.0
    return score
