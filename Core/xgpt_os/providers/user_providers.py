"""Persistent, secret-free setup of curated providers by the user.

Only template ids are stored. Endpoints, models and credential variable names
come from :mod:`xgpt_os.providers.templates`, so the UI never accepts an
arbitrary URL (which would be an SSRF risk) and no secret is duplicated here.
"""

from __future__ import annotations

import json
import os
import stat
import tempfile
from pathlib import Path

from xgpt_os.config import ProviderConfig
from xgpt_os.providers import templates

USER_PROVIDERS_FILE = "user-providers.json"
SCHEMA_VERSION = 1


class UserProviderError(ValueError):
    """Safe validation error for an unknown template."""


def path_for(data_dir: Path) -> Path:
    return data_dir / USER_PROVIDERS_FILE


def load_ids(data_dir: Path) -> tuple[str, ...]:
    try:
        payload = json.loads(path_for(data_dir).read_text(encoding="utf-8"))
    except (OSError, TypeError, ValueError):
        return ()
    if not isinstance(payload, dict) or payload.get("version") != SCHEMA_VERSION:
        return ()
    values = payload.get("templates")
    if not isinstance(values, list):
        return ()
    seen: set[str] = set()
    resolved: list[str] = []
    for value in values:
        if not isinstance(value, str):
            continue
        template = templates.get_template(value)
        if template is None or template.id in seen:
            continue
        seen.add(template.id)
        resolved.append(template.id)
    return tuple(resolved)


def _write(data_dir: Path, ids: tuple[str, ...]) -> None:
    data_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    encoded = json.dumps(
        {"version": SCHEMA_VERSION, "templates": list(ids)}, ensure_ascii=False
    ).encode("utf-8")
    handle = tempfile.NamedTemporaryFile(
        mode="wb", dir=data_dir, prefix=".user-providers-", delete=False
    )
    temporary = Path(handle.name)
    try:
        os.chmod(temporary, stat.S_IRUSR | stat.S_IWUSR)
        with handle:
            handle.write(encoded)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path_for(data_dir))
        os.chmod(path_for(data_dir), stat.S_IRUSR | stat.S_IWUSR)
    finally:
        if temporary.exists():
            temporary.unlink()


def add(data_dir: Path, template_id: str) -> tuple[str, ...]:
    source = templates.get_template(template_id)
    if source is None:
        raise UserProviderError("Unknown provider template")
    ids = load_ids(data_dir)
    if template_id not in ids:
        ids = (*ids, template_id)
    _write(data_dir, ids)
    return ids


def remove(data_dir: Path, template_id: str) -> tuple[str, ...]:
    if templates.get_template(template_id) is None:
        raise UserProviderError("Unknown provider template")
    ids = tuple(value for value in load_ids(data_dir) if value != template_id)
    if ids:
        _write(data_dir, ids)
    else:
        path_for(data_dir).unlink(missing_ok=True)
    return ids


def configs(data_dir: Path) -> tuple[ProviderConfig, ...]:
    result: list[ProviderConfig] = []
    for template_id in load_ids(data_dir):
        config = config_for(template_id)
        if config is not None:
            result.append(config)
    return tuple(result)


def config_for(template_id: str) -> ProviderConfig | None:
    source = templates.get_template(template_id)
    if source is None:
        return None
    return ProviderConfig(
        id=source.id,
        name=source.name,
        base_url=source.base_url,
        model=source.model,
        api_key_env=source.env_var,
        tasks=("chat", "analysis", "code"),  # type: ignore[arg-type]
        cost_class=source.cost_class,  # type: ignore[arg-type]
        priority=source.priority,
        enabled=True,
        key_optional=source.key_optional,
        catalog_discovery=True,
    )
