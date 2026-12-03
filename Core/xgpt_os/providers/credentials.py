"""Encrypted-at-rest-by-permission storage for user-supplied provider keys.

Keys are never returned by the API, written to audit events, or included in
errors. Only the process environment and this 0600 file in the private data
directory ever hold the raw value. Environment variables set by the operator
take precedence over stored keys.
"""

from __future__ import annotations

import json
import os
import re
import stat
import tempfile
from pathlib import Path
from typing import Iterable, Mapping

from xgpt_os.config import ProviderConfig

CREDENTIALS_FILE = "provider-credentials.json"
ENV_NAME = re.compile(r"^[A-Z][A-Z0-9_]{1,63}$")
MAX_KEY_LENGTH = 4096
SCHEMA_VERSION = 1


class CredentialError(ValueError):
    """Safe validation error; never contains the submitted secret."""


def credentials_path(data_dir: Path) -> Path:
    return data_dir / CREDENTIALS_FILE


def allowed_env_names(configs: Iterable[ProviderConfig]) -> frozenset[str]:
    return frozenset(config.api_key_env for config in configs if config.api_key_env)


def validate_env_name(env_name: str, allowed: Iterable[str]) -> str:
    if not ENV_NAME.fullmatch(env_name):
        raise CredentialError("Invalid credential variable name")
    if env_name not in set(allowed):
        raise CredentialError("Credential variable is not registered by any provider")
    return env_name


def validate_key(api_key: object) -> str:
    if not isinstance(api_key, str):
        raise CredentialError("API key must be text")
    value = api_key.strip()
    if not value or len(value) > MAX_KEY_LENGTH:
        raise CredentialError("API key length is invalid")
    if any(character.isspace() or ord(character) < 32 for character in value):
        raise CredentialError("API key contains unsupported characters")
    return value


def _read(data_dir: Path) -> dict[str, str]:
    path = credentials_path(data_dir)
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}
    except OSError:
        return {}
    try:
        payload = json.loads(raw)
    except (TypeError, ValueError):
        return {}
    if not isinstance(payload, dict) or payload.get("version") != SCHEMA_VERSION:
        return {}
    keys = payload.get("keys")
    if not isinstance(keys, dict):
        return {}
    result: dict[str, str] = {}
    for name, value in keys.items():
        if isinstance(name, str) and ENV_NAME.fullmatch(name) and isinstance(value, str):
            if value and len(value) <= MAX_KEY_LENGTH:
                result[name] = value
    return result


def _write(data_dir: Path, keys: Mapping[str, str]) -> None:
    path = credentials_path(data_dir)
    data_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    payload = {"version": SCHEMA_VERSION, "keys": dict(keys)}
    encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    handle = tempfile.NamedTemporaryFile(
        mode="wb", dir=data_dir, prefix=".provider-credentials-", delete=False
    )
    temporary = Path(handle.name)
    try:
        os.chmod(temporary, stat.S_IRUSR | stat.S_IWUSR)
        with handle:
            handle.write(encoded)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
        os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)
    finally:
        if temporary.exists():
            temporary.unlink()


def load_into_environ(data_dir: Path, configs: Iterable[ProviderConfig]) -> int:
    """Load stored keys so ``ProviderConfig.api_key`` resolves them at runtime."""

    allowed = allowed_env_names(configs)
    loaded = 0
    for name, value in _read(data_dir).items():
        if name not in allowed:
            continue
        if os.environ.get(name):
            continue
        os.environ[name] = value
        loaded += 1
    return loaded


def save(data_dir: Path, env_name: str, api_key: object, configs: Iterable[ProviderConfig]) -> None:
    allowed = allowed_env_names(configs)
    name = validate_env_name(env_name, allowed)
    value = validate_key(api_key)
    keys = _read(data_dir)
    prior = keys.get(name)
    keys[name] = value
    _write(data_dir, keys)
    # Environment variables set by the operator always win. Only update the
    # process environment when it is empty or still holds the value XGPT loaded
    # previously, never when it holds a different operator-supplied value.
    current = os.environ.get(name)
    if current is None or current == prior:
        os.environ[name] = value


def remove(data_dir: Path, env_name: str, configs: Iterable[ProviderConfig]) -> bool:
    allowed = allowed_env_names(configs)
    name = validate_env_name(env_name, allowed)
    keys = _read(data_dir)
    existed = name in keys
    prior = keys.pop(name, None)
    if keys:
        _write(data_dir, keys)
    else:
        credentials_path(data_dir).unlink(missing_ok=True)
    current = os.environ.get(name)
    if current is None or current == prior:
        os.environ.pop(name, None)
    return existed
