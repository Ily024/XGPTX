"""
Pydantic v1/v2 compatibility layer.

XGPT must run on Termux/Android where pydantic v2's pydantic-core Rust
extension cannot be installed (no prebuilt wheel for aarch64-android /
Bionic libc, Rust target unsupported). On such platforms the installer
selects pydantic v1.x + fastapi <0.115. On conventional Linux where
pydantic-core wheels exist, pydantic v2.x is used.

This module presents a single import surface so the rest of the codebase
does not need to know which pydantic major version is active.
"""

from __future__ import annotations

import json
from typing import Any

try:
    # Pydantic v2.x
    from pydantic import (
        BaseModel,
        ConfigDict,
        Field,
        ValidationError,
        field_validator,
    )

    PYDANTIC_V2 = True

    def model_config(**kwargs: Any) -> dict[str, Any]:
        """Return a v2 model_config dict."""
        return kwargs

except ImportError:  # pydantic v2 is not installed
    # Pydantic v1.x
    from pydantic import BaseModel as _V1BaseModel  # type: ignore[no-redef]
    from pydantic import Field as _V1Field
    from pydantic import ValidationError, validator

    PYDANTIC_V2 = False
    ConfigDict = dict  # type: ignore[assignment, misc]

    def Field(*args: Any, **kwargs: Any) -> Any:  # type: ignore[misc]
        """Translate Pydantic v2 list Field(min_length/max_length) to v1 min_items/max_items."""
        if "default_factory" in kwargs and kwargs.get("default_factory") is list:
            if "min_length" in kwargs:
                kwargs["min_items"] = kwargs.pop("min_length")
            if "max_length" in kwargs:
                kwargs["max_items"] = kwargs.pop("max_length")
        return _V1Field(*args, **kwargs)

    class BaseModel(_V1BaseModel):  # type: ignore[no-redef]
        """Pydantic v1 BaseModel shim providing v2-compatible methods."""

        class Config:
            extra = "forbid"
            anystr_strip_whitespace = True

        @classmethod
        def model_validate(cls, obj: Any) -> Any:
            return cls.parse_obj(obj)

        def model_dump(self, *, mode: str = "python", **kwargs: Any) -> dict[str, Any]:
            if mode == "json":
                return json.loads(self.json(**kwargs))
            return self.dict(**kwargs)

        def model_dump_json(self, **kwargs: Any) -> str:
            return self.json(**kwargs)

    def field_validator(*fields: str, **kwargs: Any) -> Any:  # type: ignore[misc]
        return validator(*fields, allow_reuse=True, **kwargs)

    def model_config(**kwargs: Any) -> dict[str, Any]:
        """Return a v1-compatible config dict."""
        return kwargs


__all__ = [
    "BaseModel",
    "ConfigDict",
    "Field",
    "PYDANTIC_V2",
    "ValidationError",
    "field_validator",
    "model_config",
]
