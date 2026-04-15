"""User domain model and related value objects."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import Enum


class Role(Enum):
    """Coarse-grained authorisation role."""

    GUEST = "guest"
    MEMBER = "member"
    MANAGER = "manager"
    ADMIN = "admin"


class Permission(Enum):
    """Fine-grained permission flags."""

    VIEW_TASK = "view_task"
    CREATE_TASK = "create_task"
    EDIT_TASK = "edit_task"
    DELETE_TASK = "delete_task"
    MANAGE_USERS = "manage_users"
    MANAGE_PROJECT = "manage_project"


ROLE_PERMISSIONS: dict[Role, frozenset[Permission]] = {
    Role.GUEST: frozenset({Permission.VIEW_TASK}),
    Role.MEMBER: frozenset({
        Permission.VIEW_TASK,
        Permission.CREATE_TASK,
        Permission.EDIT_TASK,
    }),
    Role.MANAGER: frozenset({
        Permission.VIEW_TASK,
        Permission.CREATE_TASK,
        Permission.EDIT_TASK,
        Permission.DELETE_TASK,
        Permission.MANAGE_PROJECT,
    }),
    Role.ADMIN: frozenset(Permission),
}


ROLE_RANK: dict[Role, int] = {
    Role.GUEST: 0,
    Role.MEMBER: 1,
    Role.MANAGER: 2,
    Role.ADMIN: 3,
}


@dataclass
class Preferences:
    """Per-user UI and notification preferences."""

    theme: str = "system"
    timezone: str = "UTC"
    email_digest: bool = True
    language: str = "en"
    items_per_page: int = 20

    def toggle_email_digest(self) -> bool:
        self.email_digest = not self.email_digest
        return self.email_digest

    def set_theme(self, theme: str) -> None:
        allowed = {"system", "light", "dark", "high_contrast"}
        normalized = theme.strip().lower()
        if normalized not in allowed:
            raise ValueError(
                f"unknown theme {theme!r}; expected one of {sorted(allowed)}"
            )
        self.theme = normalized

    def set_items_per_page(self, count: int) -> None:
        if not isinstance(count, int) or isinstance(count, bool):
            raise TypeError("items_per_page must be an int")
        if not 5 <= count <= 200:
            raise ValueError("items_per_page must be in [5, 200]")
        self.items_per_page = count


@dataclass
class LoginRecord:
    """Single entry in the per-user login audit log."""

    at: datetime
    success: bool
    ip: str = ""
    user_agent: str = ""


@dataclass
class User:
    """A registered application user."""

    username: str
    password_hash: str
    email: str = ""
    role: Role = Role.MEMBER
    created_at: datetime = field(default_factory=datetime.utcnow)
    last_login_at: datetime | None = None
    is_active: bool = True
    failed_attempts: int = 0
    locked_until: datetime | None = None
    preferences: Preferences = field(default_factory=Preferences)
    extra_permissions: set[Permission] = field(default_factory=set)
    revoked_permissions: set[Permission] = field(default_factory=set)
    login_history: list[LoginRecord] = field(default_factory=list)
    login_history_limit: int = 25

    # ------------------------------------------------------------------
    # State helpers
    # ------------------------------------------------------------------
    def deactivate(self, reason: str = "") -> None:
        if not self.is_active:
            return
        self.is_active = False
        self.locked_until = None
        if reason:
            self.preferences.set_theme("system")  # reset visible state
            self._audit("deactivated", reason)

    def reactivate(self) -> None:
        self.is_active = True
        self.failed_attempts = 0
        self.locked_until = None

    def record_login(self, *, ip: str = "", user_agent: str = "") -> None:
        now = datetime.utcnow()
        self.last_login_at = now
        self.failed_attempts = 0
        self.locked_until = None
        entry = LoginRecord(at=now, success=True, ip=ip, user_agent=user_agent)
        self.login_history.append(entry)
        self._trim_login_history()

    def record_failed_attempt(self, *, ip: str = "") -> int:
        self.failed_attempts += 1
        entry = LoginRecord(
            at=datetime.utcnow(), success=False, ip=ip
        )
        self.login_history.append(entry)
        self._trim_login_history()
        return self.failed_attempts

    def _trim_login_history(self) -> None:
        if len(self.login_history) > self.login_history_limit:
            drop = len(self.login_history) - self.login_history_limit
            del self.login_history[:drop]

    def _audit(self, event: str, detail: str) -> None:
        # Placeholder hook for audit-log integration.
        _ = (event, detail)

    def lock(self, until: datetime) -> None:
        if not isinstance(until, datetime):
            raise TypeError("until must be a datetime")
        if until <= datetime.utcnow():
            raise ValueError("until must be in the future")
        self.locked_until = until

    def lock_for(self, duration: timedelta) -> datetime:
        if duration.total_seconds() <= 0:
            raise ValueError("duration must be positive")
        self.locked_until = datetime.utcnow() + duration
        return self.locked_until

    def unlock(self) -> None:
        self.locked_until = None
        self.failed_attempts = 0

    def is_locked(self, now: datetime | None = None) -> bool:
        if self.locked_until is None:
            return False
        current = now or datetime.utcnow()
        if self.locked_until <= current:
            # Lazy clean-up of expired locks so callers see a fresh state.
            self.locked_until = None
            return False
        return True

    # ------------------------------------------------------------------
    # Permissions
    # ------------------------------------------------------------------
    def permissions(self) -> frozenset[Permission]:
        base = ROLE_PERMISSIONS.get(self.role, frozenset())
        effective = (base | frozenset(self.extra_permissions)) - self.revoked_permissions
        return effective

    def has_permission(self, perm: Permission) -> bool:
        if not self.is_active:
            return False
        if self.is_locked():
            return False
        return perm in self.permissions()

    def grant(self, perm: Permission) -> None:
        if not isinstance(perm, Permission):
            raise TypeError("perm must be a Permission")
        self.revoked_permissions.discard(perm)
        self.extra_permissions.add(perm)

    def revoke(self, perm: Permission) -> None:
        if not isinstance(perm, Permission):
            raise TypeError("perm must be a Permission")
        self.extra_permissions.discard(perm)
        self.revoked_permissions.add(perm)

    def promote(self, role: Role) -> Role:
        if not isinstance(role, Role):
            raise TypeError("role must be a Role")
        previous = self.role
        if ROLE_RANK[role] <= ROLE_RANK[previous]:
            raise ValueError(
                f"promote() requires a higher rank than current {previous.value}"
            )
        self.role = role
        return previous

    def demote(self, role: Role) -> Role:
        if not isinstance(role, Role):
            raise TypeError("role must be a Role")
        previous = self.role
        if ROLE_RANK[role] >= ROLE_RANK[previous]:
            raise ValueError(
                f"demote() requires a lower rank than current {previous.value}"
            )
        self.role = role
        return previous

    def outranks(self, other: "User") -> bool:
        return ROLE_RANK[self.role] > ROLE_RANK[other.role]

    def __str__(self) -> str:
        state = "active" if self.is_active else "disabled"
        if self.is_locked():
            state = "locked"
        return f"User({self.username}, {self.role.value}, {state})"
