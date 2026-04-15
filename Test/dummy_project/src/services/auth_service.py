"""Authentication service: registration, login, sessions, lockout."""
from __future__ import annotations

import hashlib
import secrets
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from ..models.user import Permission, Role, User
from ..storage.user_store import UserStore
from ..utils.logger import get_logger
from ..utils.validators import (
    validate_email,
    validate_password,
    validate_username,
)

_SALT_BYTES = 16
_HASH_ITERATIONS = 120_000
_LOCK_MINUTES = 15
_MIN_PASSWORD_HISTORY = 3


class AuthError(Exception):
    """Base class for authentication failures."""


class InvalidCredentials(AuthError):
    """Username or password is wrong."""


class AccountLocked(AuthError):
    """Account is temporarily locked after too many failed attempts."""


class AccountDisabled(AuthError):
    """Account has been explicitly deactivated."""


class PasswordReused(AuthError):
    """Raised when a user tries to reset to one of their recent passwords."""


@dataclass
class Session:
    """A logged-in session for a given user."""

    token: str
    user: User
    expires_at: datetime
    last_seen_at: datetime = field(default_factory=datetime.utcnow)
    created_at: datetime = field(default_factory=datetime.utcnow)
    ip: str = ""

    def is_expired(self, now: datetime | None = None) -> bool:
        now = now or datetime.utcnow()
        return now >= self.expires_at

    def touch(self, now: datetime | None = None) -> None:
        self.last_seen_at = now or datetime.utcnow()


class AuthService:
    """Registers users, logs them in, and tracks active sessions."""

    def __init__(self, users: UserStore, *,
                 max_failed_attempts: int = 5,
                 session_ttl: timedelta = timedelta(hours=1),
                 idle_timeout: timedelta = timedelta(minutes=30)) -> None:
        self._users = users
        self._max_failed_attempts = max_failed_attempts
        self._session_ttl = session_ttl
        self._idle_timeout = idle_timeout
        self._sessions: dict[str, Session] = {}
        self._password_history: dict[str, list[str]] = {}
        self._log = get_logger("auth")

    # ------------------------------------------------------------------
    # Password hashing (PBKDF2 via hashlib)
    # ------------------------------------------------------------------
    @staticmethod
    def _hash_password(password: str, salt: str) -> str:
        if not isinstance(password, str):
            raise TypeError("password must be a string")
        if not isinstance(salt, str) or not salt:
            raise ValueError("salt must be a non-empty string")

        raw_salt = bytes.fromhex(salt) if all(c in "0123456789abcdef" for c in salt) else salt.encode()
        derived = hashlib.pbkdf2_hmac(
            "sha256",
            password.encode("utf-8"),
            raw_salt,
            _HASH_ITERATIONS,
        )
        digest = derived.hex()
        return f"pbkdf2_sha256${_HASH_ITERATIONS}${salt}${digest}"

    @classmethod
    def _verify_password(cls, password: str, stored: str) -> bool:
        if not stored or "$" not in stored:
            return False

        parts = stored.split("$")
        if len(parts) != 4:
            return False

        algo, iterations_str, salt, _digest = parts
        if algo != "pbkdf2_sha256":
            return False
        try:
            iterations = int(iterations_str)
        except ValueError:
            return False

        raw_salt = bytes.fromhex(salt) if all(c in "0123456789abcdef" for c in salt) else salt.encode()
        candidate = hashlib.pbkdf2_hmac(
            "sha256",
            password.encode("utf-8"),
            raw_salt,
            iterations,
        )
        expected = f"pbkdf2_sha256${iterations}${salt}${candidate.hex()}"
        return secrets.compare_digest(expected, stored)

    def _remember_previous_password(self, username: str, password_hash: str) -> None:
        history = self._password_history.setdefault(username, [])
        history.append(password_hash)
        if len(history) > _MIN_PASSWORD_HISTORY:
            del history[0: len(history) - _MIN_PASSWORD_HISTORY]

    def _matches_recent_password(self, username: str, password: str) -> bool:
        history = self._password_history.get(username, [])
        for stored in history:
            if self._verify_password(password, stored):
                return True
        return False

    # ------------------------------------------------------------------
    # Registration / login
    # ------------------------------------------------------------------
    def register(self, username: str, password: str, *,
                 email: str = "", role: Role = Role.MEMBER) -> User:
        validate_username(username)
        validate_password(password)
        if email:
            validate_email(email)

        existing = self._users.find_by_username(username)
        if existing is not None:
            self._log.warning("Rejected duplicate registration for %s", username)
            raise AuthError(f"user already exists: {username}")

        if email:
            by_email = self._users.find_by_email(email)
            if by_email is not None:
                self._log.warning("Rejected duplicate email: %s", email)
                raise AuthError(f"email already registered: {email}")

        salt = secrets.token_hex(_SALT_BYTES)
        password_hash = self._hash_password(password, salt)
        user = User(
            username=username,
            password_hash=password_hash,
            email=email,
            role=role,
        )
        self._users.add(user)
        self._remember_previous_password(username, password_hash)
        self._log.info("Registered %s with role=%s", user, role.value)
        return user

    def login(self, username: str, password: str, *, ip: str = "") -> Session:
        user = self._users.find_by_username(username)
        if user is None:
            self._log.info("Login attempt for unknown user: %s", username)
            raise InvalidCredentials("unknown user")

        if not user.is_active:
            self._log.warning("Login blocked — disabled account: %s", user)
            raise AccountDisabled("account is deactivated")

        now = datetime.utcnow()
        if user.is_locked(now):
            remaining = user.locked_until - now if user.locked_until else timedelta(0)
            self._log.warning("Login blocked — locked account: %s (%ss left)",
                              user, int(remaining.total_seconds()))
            raise AccountLocked(
                f"account locked until {user.locked_until.isoformat()}"
            )

        if not self._verify_password(password, user.password_hash):
            user.record_failed_attempt()
            attempts_left = self._max_failed_attempts - user.failed_attempts
            if user.failed_attempts >= self._max_failed_attempts:
                user.lock(now + timedelta(minutes=_LOCK_MINUTES))
                self._log.warning(
                    "Locked %s after %s failed attempts (lockout %sm)",
                    user, user.failed_attempts, _LOCK_MINUTES,
                )
            else:
                self._log.info("Bad password for %s (%s attempts left)",
                               user, max(attempts_left, 0))
            raise InvalidCredentials("invalid password")

        user.record_login()
        session = self._issue_session(user, ip=ip)
        self._log.info("Logged in %s (session=%s, ip=%s)",
                       user, session.token[:8], ip or "-")
        return session

    def logout(self, token: str) -> bool:
        session = self._sessions.pop(token, None)
        if session is None:
            return False
        self._log.info("Logged out %s (session=%s)",
                       session.user, token[:8])
        return True

    def logout_all(self, user: User) -> int:
        tokens = [t for t, s in self._sessions.items() if s.user is user]
        for token in tokens:
            del self._sessions[token]
        if tokens:
            self._log.info("Revoked %d session(s) for %s", len(tokens), user)
        return len(tokens)

    # ------------------------------------------------------------------
    # Password & role management
    # ------------------------------------------------------------------
    def change_password(self, user: User, old: str, new: str) -> None:
        if not self._verify_password(old, user.password_hash):
            self._log.warning("Password change rejected for %s — bad old password", user)
            raise InvalidCredentials("old password is wrong")

        if old == new:
            raise ValueError("new password must differ from the old one")

        validate_password(new)

        if self._matches_recent_password(user.username, new):
            self._log.warning("Password change rejected for %s — reused recent password", user)
            raise PasswordReused("cannot reuse one of your recent passwords")

        salt = secrets.token_hex(_SALT_BYTES)
        user.password_hash = self._hash_password(new, salt)
        self._remember_previous_password(user.username, user.password_hash)
        revoked = self.logout_all(user)
        self._log.info("Password changed for %s (revoked %s session(s))", user, revoked)

    def reset_password(self, user: User, new: str) -> None:
        validate_password(new)
        salt = secrets.token_hex(_SALT_BYTES)
        user.password_hash = self._hash_password(new, salt)
        user.failed_attempts = 0
        user.locked_until = None
        self._remember_previous_password(user.username, user.password_hash)
        self.logout_all(user)
        self._log.info("Password reset for %s", user)

    def require_permission(self, user: User, perm: Permission) -> None:
        if not user.is_active:
            raise AuthError(f"{user} is disabled")
        if user.is_locked():
            raise AuthError(f"{user} is locked")
        if not user.has_permission(perm):
            self._log.warning("Permission denied: %s lacks %s", user, perm.value)
            raise AuthError(f"{user} is missing permission {perm.value}")

    # ------------------------------------------------------------------
    # Session helpers
    # ------------------------------------------------------------------
    def _issue_session(self, user: User, *, ip: str = "") -> Session:
        token = secrets.token_urlsafe(24)
        while token in self._sessions:
            token = secrets.token_urlsafe(24)

        session = Session(
            token=token,
            user=user,
            expires_at=datetime.utcnow() + self._session_ttl,
            ip=ip,
        )
        self._sessions[token] = session
        return session

    def whoami(self, token: str) -> User | None:
        session = self._sessions.get(token)
        if session is None:
            return None

        now = datetime.utcnow()
        if session.is_expired(now):
            del self._sessions[token]
            self._log.info("Session expired for %s", session.user)
            return None

        idle_for = now - session.last_seen_at
        if idle_for > self._idle_timeout:
            del self._sessions[token]
            self._log.info("Session idle timeout for %s (%ss)",
                           session.user, int(idle_for.total_seconds()))
            return None

        session.touch(now)
        return session.user

    def purge_expired(self) -> int:
        now = datetime.utcnow()
        expired: list[str] = []
        for token, session in self._sessions.items():
            idle_for = now - session.last_seen_at
            if session.is_expired(now) or idle_for > self._idle_timeout:
                expired.append(token)
        for token in expired:
            del self._sessions[token]
        if expired:
            self._log.info("Purged %d expired session(s)", len(expired))
        return len(expired)

    def security_audit(self, *,
                       now: datetime | None = None,
                       idle_warning: timedelta = timedelta(days=30)) -> dict[str, object]:
        """Inspect all users and sessions and return a security report.

        The report lists accounts that look suspicious — locked,
        disabled, idle, or repeatedly failing to log in — along with a
        global count of active and stale sessions.
        """
        now = now or datetime.utcnow()

        locked: list[str] = []
        disabled: list[str] = []
        idle: list[dict[str, object]] = []
        abusive: list[dict[str, object]] = []
        never_logged_in: list[str] = []

        for user in self._users.all():
            if user.is_locked(now):
                locked.append(user.username)

            if not user.is_active:
                disabled.append(user.username)
                continue

            if user.last_login_at is None:
                never_logged_in.append(user.username)
            elif now - user.last_login_at > idle_warning:
                idle.append({
                    "username": user.username,
                    "last_login_at": user.last_login_at.isoformat(),
                    "idle_days": (now - user.last_login_at).days,
                })

            recent_failures = [
                r for r in user.login_history
                if not r.success and (now - r.at) <= timedelta(days=1)
            ]
            if len(recent_failures) >= max(self._max_failed_attempts - 1, 2):
                abusive.append({
                    "username": user.username,
                    "recent_failures": len(recent_failures),
                })

        active_count = 0
        stale_count = 0
        for session in list(self._sessions.values()):
            if session.is_expired(now):
                stale_count += 1
                continue
            if now - session.last_seen_at > self._idle_timeout:
                stale_count += 1
                continue
            active_count += 1

        severity = "ok"
        if abusive or len(locked) > 3:
            severity = "high"
        elif locked or idle:
            severity = "medium"

        return {
            "generated_at": now.isoformat(),
            "severity": severity,
            "locked": locked,
            "disabled": disabled,
            "idle": idle,
            "abusive": abusive,
            "never_logged_in": never_logged_in,
            "active_sessions": active_count,
            "stale_sessions": stale_count,
            "total_users": len(list(self._users.all())),
        }

    def active_sessions(self, user: User | None = None) -> list[Session]:
        self.purge_expired()
        if user is None:
            return list(self._sessions.values())
        return [s for s in self._sessions.values() if s.user is user]
