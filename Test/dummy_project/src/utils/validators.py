"""Input validation helpers."""
from __future__ import annotations

import re

_USERNAME_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9_.-]{2,31}$")
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class ValidationError(ValueError):
    """Raised when an input fails validation."""


def validate_username(username: str) -> None:
    if not isinstance(username, str):
        raise ValidationError("username must be a string")
    if not _USERNAME_RE.match(username):
        raise ValidationError(f"invalid username: {username!r}")


def validate_email(email: str) -> None:
    if not isinstance(email, str):
        raise ValidationError("email must be a string")
    if not _EMAIL_RE.match(email):
        raise ValidationError(f"invalid email: {email!r}")


def validate_password(password: str) -> None:
    if not isinstance(password, str):
        raise ValidationError("password must be a string")
    if len(password) < 8:
        raise ValidationError("password must be at least 8 characters")
    if password.isalpha() or password.isdigit():
        raise ValidationError("password must contain letters and digits")
    if password.lower() == password and password.upper() == password:
        raise ValidationError("password must contain mixed case or symbols")


def validate_priority(priority: int) -> None:
    if not isinstance(priority, int) or isinstance(priority, bool):
        raise ValidationError("priority must be an int")
    if not 1 <= priority <= 10:
        raise ValidationError("priority must be in [1, 10]")


def validate_tag_name(name: str) -> None:
    if not isinstance(name, str) or not name.strip():
        raise ValidationError("tag name must be a non-empty string")
    if len(name) > 32:
        raise ValidationError("tag name is too long")


def ensure_non_empty(value: str, field_name: str) -> None:
    if not isinstance(value, str) or not value.strip():
        raise ValidationError(f"{field_name} must be a non-empty string")
