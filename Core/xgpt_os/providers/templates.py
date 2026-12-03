"""Public, curated provider setup presets.

Templates are derived from the existing discovery sources so there is one
source of truth for endpoints and credential variable names. No secret value is
ever stored here; only the *name* of the environment variable is exposed.
"""

from __future__ import annotations

from typing import Any

from xgpt_os.providers.discovery import KNOWN_SOURCES, ProviderSource

# Legacy/parallel IDs that older .env or launcher presets may have written.
# They resolve to canonical template IDs so stored credentials, probes and UI
# actions keep working without duplicating provider state.
ALIASES: dict[str, str] = {
    "openrouter-free": "openrouter-auto",
    "github-models-auto": "groq-auto",  # retired upstream; never resurrect
}

TEMPLATE_IDS = frozenset(source.id for source in KNOWN_SOURCES if not source.retired)


def canonical_id(template_id: str) -> str:
    value = (template_id or "").strip()
    return ALIASES.get(value, value)


def public_templates() -> list[dict[str, Any]]:
    return [
        {
            "id": source.id,
            "name": source.name,
            "env_var": source.env_var,
            "base_url": source.base_url,
            "model": source.model,
            "cost_class": source.cost_class,
            "key_optional": source.key_optional,
        }
        for source in KNOWN_SOURCES
        if not source.retired
    ]


def get_template(template_id: str) -> ProviderSource | None:
    resolved = canonical_id(template_id)
    return next(
        (
            source
            for source in KNOWN_SOURCES
            if source.id == resolved and not source.retired
        ),
        None,
    )
