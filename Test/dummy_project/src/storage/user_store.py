"""In-memory user storage with secondary indexes."""
from __future__ import annotations

from typing import Iterable, Iterator

from ..models.user import Role, User


class DuplicateUserError(ValueError):
    """Raised when a username or email is already taken."""


class UserStore:
    """A tiny persistence layer for :class:`User` objects."""

    def __init__(self) -> None:
        self._by_username: dict[str, User] = {}
        self._by_email: dict[str, User] = {}

    # ------------------------------------------------------------------
    # Writes
    # ------------------------------------------------------------------
    def add(self, user: User) -> User:
        key = user.username.lower()
        email = user.email.lower()
        if key in self._by_username:
            raise DuplicateUserError(f"username already taken: {user.username}")
        if email and email in self._by_email:
            raise DuplicateUserError(f"email already taken: {user.email}")
        self._by_username[key] = user
        if email:
            self._by_email[email] = user
        return user

    def remove(self, username: str) -> User | None:
        user = self._by_username.pop(username.lower(), None)
        if user and user.email:
            self._by_email.pop(user.email.lower(), None)
        return user

    def update_email(self, user: User, new_email: str) -> None:
        new_key = new_email.lower()
        if new_key in self._by_email and self._by_email[new_key] is not user:
            raise DuplicateUserError(f"email already taken: {new_email}")
        if user.email:
            self._by_email.pop(user.email.lower(), None)
        user.email = new_email
        if new_email:
            self._by_email[new_key] = user

    # ------------------------------------------------------------------
    # Reads
    # ------------------------------------------------------------------
    def find_by_username(self, username: str) -> User | None:
        return self._by_username.get(username.lower())

    def find_by_email(self, email: str) -> User | None:
        return self._by_email.get(email.lower())

    def by_role(self, role: Role) -> list[User]:
        return [u for u in self._by_username.values() if u.role == role]

    def active(self) -> list[User]:
        return [u for u in self._by_username.values() if u.is_active]

    def search(self, query: str) -> list[User]:
        q = query.lower().strip()
        if not q:
            return []
        return [u for u in self._by_username.values()
                if q in u.username.lower() or q in (u.email or "").lower()]

    def all(self) -> Iterable[User]:
        return list(self._by_username.values())

    def bulk_add(self, users: Iterable[User]) -> None:
        for u in users:
            self.add(u)

    def __iter__(self) -> Iterator[User]:
        return iter(self._by_username.values())

    def __len__(self) -> int:
        return len(self._by_username)

    def __contains__(self, username: object) -> bool:
        return isinstance(username, str) and username.lower() in self._by_username
