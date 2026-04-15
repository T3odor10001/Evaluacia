"""Small text / formatting helpers."""
from __future__ import annotations

import re
import unicodedata

_SLUG_RE = re.compile(r"[^a-z0-9]+")


def slugify(value: str) -> str:
    value = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode()
    value = value.lower().strip()
    value = _SLUG_RE.sub("-", value).strip("-")
    return value or "item"


def truncate(value: str, limit: int = 80, suffix: str = "…") -> str:
    if limit <= 0:
        return ""
    if len(value) <= limit:
        return value
    cut = max(limit - len(suffix), 0)
    return value[:cut] + suffix


def pluralize(word: str, count: int, plural: str | None = None) -> str:
    if count == 1:
        return f"1 {word}"
    return f"{count} {plural or word + 's'}"


def join_sentence(parts: list[str]) -> str:
    items = [p for p in parts if p]
    if not items:
        return ""
    if len(items) == 1:
        return items[0]
    if len(items) == 2:
        return f"{items[0]} and {items[1]}"
    return ", ".join(items[:-1]) + f", and {items[-1]}"
