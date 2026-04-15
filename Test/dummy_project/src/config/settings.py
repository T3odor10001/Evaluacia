"""Application settings.

Plain configuration object — *not* a singleton. Callers are expected to
build one at startup (see :func:`main.main`) and pass it where needed.
Values can be supplied through keyword arguments, loaded from a ``dict``
or merged from environment variables with a common prefix.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field, replace
from typing import Any, Mapping


@dataclass
class Settings:
    """Strongly-typed configuration container."""

    app_name: str = "TaskFlow"
    version: str = "0.2.0"
    debug: bool = False
    max_failed_attempts: int = 5
    session_ttl_minutes: int = 60
    max_tasks_per_user: int = 500
    max_comment_length: int = 2000
    default_task_priority: int = 5
    email_enabled: bool = True
    allowed_origins: list[str] = field(default_factory=lambda: ["http://localhost"])
    extras: dict[str, Any] = field(default_factory=dict)

    # ------------------------------------------------------------------
    # Construction helpers
    # ------------------------------------------------------------------
    @classmethod
    def from_defaults(cls) -> "Settings":
        """Return a sensible default configuration."""
        return cls(debug=True)

    @classmethod
    def from_mapping(cls, data: Mapping[str, Any]) -> "Settings":
        """Build a :class:`Settings` from an arbitrary mapping.

        Unknown keys are kept on :attr:`extras` so downstream code that
        looks them up via :meth:`get` still finds them.
        """
        known = {f.name for f in cls.__dataclass_fields__.values()}
        known_kwargs: dict[str, Any] = {}
        extras: dict[str, Any] = {}
        for key, value in data.items():
            if key in known and key != "extras":
                known_kwargs[key] = _coerce(key, value)
            else:
                extras[key] = value
        known_kwargs.setdefault("extras", extras)
        settings = cls(**known_kwargs)
        settings.validate()
        return settings

    @classmethod
    def from_env(cls, prefix: str = "TASKFLOW_") -> "Settings":
        """Create :class:`Settings` from environment variables.

        Variables are expected to be named ``TASKFLOW_MAX_FAILED_ATTEMPTS``,
        ``TASKFLOW_DEBUG`` and so on.  Unknown variables are ignored.
        """
        raw: dict[str, Any] = {}
        for key, value in os.environ.items():
            if not key.startswith(prefix):
                continue
            raw[key[len(prefix):].lower()] = value
        return cls.from_mapping(raw)

    # ------------------------------------------------------------------
    # Access helpers
    # ------------------------------------------------------------------
    def get(self, key: str, default: Any = None) -> Any:
        if key in self.__dataclass_fields__:
            return getattr(self, key)
        return self.extras.get(key, default)

    def set(self, key: str, value: Any) -> None:
        if key in self.__dataclass_fields__ and key != "extras":
            setattr(self, key, _coerce(key, value))
        else:
            self.extras[key] = value

    def merge(self, overrides: Mapping[str, Any]) -> "Settings":
        """Return a copy of ``self`` with ``overrides`` applied."""
        allowed = {k: _coerce(k, v) for k, v in overrides.items()
                   if k in self.__dataclass_fields__ and k != "extras"}
        extra_overrides = {k: v for k, v in overrides.items()
                           if k not in self.__dataclass_fields__}
        merged = replace(self, **allowed)
        if extra_overrides:
            merged.extras = {**self.extras, **extra_overrides}
        merged.validate()
        return merged

    # ------------------------------------------------------------------
    # Invariants
    # ------------------------------------------------------------------
    def validate(self) -> None:
        if self.max_failed_attempts < 1:
            raise ValueError("max_failed_attempts must be >= 1")
        if self.session_ttl_minutes < 1:
            raise ValueError("session_ttl_minutes must be >= 1")
        if not 1 <= self.default_task_priority <= 10:
            raise ValueError("default_task_priority must be in [1, 10]")
        if self.max_tasks_per_user < 1:
            raise ValueError("max_tasks_per_user must be >= 1")


def _coerce(key: str, value: Any) -> Any:
    """Best-effort string -> native conversion for env-style inputs."""
    hints = {
        "debug": bool, "email_enabled": bool,
        "max_failed_attempts": int, "session_ttl_minutes": int,
        "max_tasks_per_user": int, "max_comment_length": int,
        "default_task_priority": int,
    }
    target = hints.get(key)
    if target is bool and isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "on"}
    if target is int and isinstance(value, str):
        return int(value)
    if key == "allowed_origins" and isinstance(value, str):
        return [p.strip() for p in value.split(",") if p.strip()]
    return value
