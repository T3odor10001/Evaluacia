"""Task, tag, comment and history models."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import Enum
from typing import TYPE_CHECKING, Iterable

from .user import User

if TYPE_CHECKING:
    from .project import Project


class TaskStatus(Enum):
    OPEN = "open"
    IN_PROGRESS = "in_progress"
    BLOCKED = "blocked"
    REVIEW = "review"
    DONE = "done"
    CANCELLED = "cancelled"


class TaskKind(Enum):
    BUG = "bug"
    FEATURE = "feature"
    CHORE = "chore"
    EPIC = "epic"


@dataclass(frozen=True)
class Tag:
    """A colored label that can be attached to many tasks."""

    name: str
    color: str = "#888888"


@dataclass
class Comment:
    """A free-form note left on a task."""

    author: User
    body: str
    created_at: datetime = field(default_factory=datetime.utcnow)
    edited_at: datetime | None = None

    def edit(self, new_body: str) -> None:
        self.body = new_body
        self.edited_at = datetime.utcnow()


@dataclass
class Checklist:
    """Ordered list of sub-items, each with a done flag."""

    items: list[tuple[str, bool]] = field(default_factory=list)

    def add(self, text: str) -> None:
        self.items.append((text, False))

    def toggle(self, index: int) -> None:
        text, done = self.items[index]
        self.items[index] = (text, not done)

    def completion(self) -> float:
        if not self.items:
            return 0.0
        done = sum(1 for _, d in self.items if d)
        return done / len(self.items)


@dataclass
class HistoryEntry:
    """A single audit log line attached to a task."""

    actor: User
    field_name: str
    old: object
    new: object
    at: datetime = field(default_factory=datetime.utcnow)


@dataclass
class Task:
    """A unit of work."""

    title: str
    owner: User
    kind: TaskKind = TaskKind.CHORE
    priority: int = 5
    status: TaskStatus = TaskStatus.OPEN
    due_date: datetime = field(default_factory=lambda: datetime.utcnow() + timedelta(days=7))
    description: str = ""
    project: "Project | None" = None
    parent: "Task | None" = None
    tags: set[Tag] = field(default_factory=set)
    comments: list[Comment] = field(default_factory=list)
    checklist: Checklist = field(default_factory=Checklist)
    estimate_hours: float | None = None
    spent_hours: float = 0.0
    watchers: set[User] = field(default_factory=set)
    history: list[HistoryEntry] = field(default_factory=list)
    created_at: datetime = field(default_factory=datetime.utcnow)
    updated_at: datetime = field(default_factory=datetime.utcnow)

    # ------------------------------------------------------------------
    # Mutations (all go through ``_change`` so they get audited)
    # ------------------------------------------------------------------
    def _change(self, actor: User, field_name: str, new_value: object) -> None:
        old = getattr(self, field_name)
        if old == new_value:
            return
        setattr(self, field_name, new_value)
        self.updated_at = datetime.utcnow()
        self.history.append(HistoryEntry(actor=actor, field_name=field_name,
                                         old=old, new=new_value))

    def rename(self, actor: User, title: str) -> None:
        self._change(actor, "title", title)

    def set_priority(self, actor: User, priority: int) -> None:
        if not 1 <= priority <= 10:
            raise ValueError("priority must be in [1, 10]")
        self._change(actor, "priority", priority)

    def set_status(self, actor: User, status: TaskStatus) -> None:
        self._change(actor, "status", status)

    def reassign(self, actor: User, new_owner: User) -> None:
        self._change(actor, "owner", new_owner)

    def mark_done(self, actor: User | None = None) -> None:
        self.set_status(actor or self.owner, TaskStatus.DONE)

    def reopen(self, actor: User) -> None:
        self.set_status(actor, TaskStatus.OPEN)

    # ------------------------------------------------------------------
    # Collections
    # ------------------------------------------------------------------
    def add_tag(self, tag: Tag) -> None:
        self.tags.add(tag)

    def remove_tag(self, tag: Tag) -> None:
        self.tags.discard(tag)

    def add_comment(self, comment: Comment) -> None:
        self.comments.append(comment)

    def watch(self, user: User) -> None:
        self.watchers.add(user)

    def unwatch(self, user: User) -> None:
        self.watchers.discard(user)

    # ------------------------------------------------------------------
    # Derived
    # ------------------------------------------------------------------
    def is_open(self) -> bool:
        return self.status not in {TaskStatus.DONE, TaskStatus.CANCELLED}

    def is_overdue(self, now: datetime | None = None) -> bool:
        now = now or datetime.utcnow()
        return self.is_open() and self.due_date < now

    def remaining_hours(self) -> float | None:
        if self.estimate_hours is None:
            return None
        return max(self.estimate_hours - self.spent_hours, 0.0)

    def log_work(self, hours: float) -> None:
        if hours < 0:
            raise ValueError("hours must be non-negative")
        self.spent_hours += hours
        self.updated_at = datetime.utcnow()

    def has_any_tag(self, names: Iterable[str]) -> bool:
        targets = {n.lower() for n in names}
        return any(t.name.lower() in targets for t in self.tags)

    def __str__(self) -> str:
        flag = " !" if self.is_overdue() else ""
        return f"[{self.kind.value}] {self.title} (p={self.priority}, {self.status.value}){flag}"
