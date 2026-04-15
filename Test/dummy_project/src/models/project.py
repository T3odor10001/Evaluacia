"""Project and milestone models."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from .task import Task, TaskStatus
from .user import User


@dataclass
class Milestone:
    """A dated goal grouping a subset of a project's tasks."""

    name: str
    due: datetime
    description: str = ""
    reached_at: datetime | None = None

    def mark_reached(self) -> None:
        self.reached_at = datetime.utcnow()

    def is_reached(self) -> bool:
        return self.reached_at is not None

    def is_overdue(self, now: datetime | None = None) -> bool:
        now = now or datetime.utcnow()
        return not self.is_reached() and self.due < now


@dataclass
class Project:
    """A collection of tasks owned by a user and worked on by members."""

    name: str
    owner: User
    description: str = ""
    tasks: list[Task] = field(default_factory=list)
    members: set[User] = field(default_factory=set)
    milestones: list[Milestone] = field(default_factory=list)
    budget_hours: float | None = None
    created_at: datetime = field(default_factory=datetime.utcnow)
    archived: bool = False

    # Membership ---------------------------------------------------------
    def add_member(self, user: User) -> None:
        if user == self.owner:
            return
        self.members.add(user)

    def remove_member(self, user: User) -> None:
        self.members.discard(user)

    def everyone(self) -> set[User]:
        return {self.owner, *self.members}

    # Tasks --------------------------------------------------------------
    def add_task(self, task: Task) -> None:
        task.project = self
        self.tasks.append(task)

    def remove_task(self, task: Task) -> None:
        self.tasks = [t for t in self.tasks if t is not task]

    def open_tasks(self) -> list[Task]:
        return [t for t in self.tasks if t.is_open()]

    def done_tasks(self) -> list[Task]:
        return [t for t in self.tasks if t.status == TaskStatus.DONE]

    def tasks_by_owner(self, user: User) -> list[Task]:
        return [t for t in self.tasks if t.owner == user]

    # Milestones ---------------------------------------------------------
    def add_milestone(self, milestone: Milestone) -> None:
        self.milestones.append(milestone)

    def next_milestone(self, now: datetime | None = None) -> Milestone | None:
        now = now or datetime.utcnow()
        upcoming = [m for m in self.milestones if not m.is_reached() and m.due >= now]
        if not upcoming:
            return None
        return min(upcoming, key=lambda m: m.due)

    # Progress -----------------------------------------------------------
    def progress(self) -> float:
        if not self.tasks:
            return 0.0
        done = sum(1 for t in self.tasks if t.status == TaskStatus.DONE)
        return done / len(self.tasks)

    def hours_spent(self) -> float:
        return sum(t.spent_hours for t in self.tasks)

    def hours_remaining(self) -> float | None:
        if self.budget_hours is None:
            return None
        return max(self.budget_hours - self.hours_spent(), 0.0)

    def archive(self) -> None:
        self.archived = True

    # ------------------------------------------------------------------
    # Reporting
    # ------------------------------------------------------------------
    def health_report(self, now: datetime | None = None) -> dict[str, object]:
        """Produce a per-project health snapshot.

        Looks at task progress, milestone status, budget consumption,
        per-member workload and overdue work, then collapses the whole
        picture into a coarse health label.
        """
        now = now or datetime.utcnow()

        total_tasks = len(self.tasks)
        done_tasks = 0
        open_tasks = 0
        overdue_tasks = 0
        by_owner: dict[str, int] = {}

        for task in self.tasks:
            if task.status == TaskStatus.DONE:
                done_tasks += 1
            else:
                open_tasks += 1
            if task.is_overdue(now):
                overdue_tasks += 1
            by_owner[task.owner.username] = (
                by_owner.get(task.owner.username, 0) + 1
            )

        milestones_total = len(self.milestones)
        milestones_reached = sum(1 for m in self.milestones if m.is_reached())
        milestones_overdue = sum(
            1 for m in self.milestones if m.is_overdue(now)
        )

        nxt = self.next_milestone(now)
        next_preview = None
        if nxt is not None:
            days_until = max((nxt.due - now).days, 0)
            next_preview = {
                "name": nxt.name,
                "due": nxt.due.isoformat(),
                "days_until": days_until,
            }

        spent = self.hours_spent()
        budget_usage = None
        if self.budget_hours is not None and self.budget_hours > 0:
            budget_usage = round(spent / self.budget_hours, 3)

        progress = self.progress()
        if self.archived:
            health = "archived"
        elif overdue_tasks > 5 or milestones_overdue > 0:
            health = "at_risk"
        elif progress >= 0.8:
            health = "on_track"
        elif open_tasks == 0 and total_tasks > 0:
            health = "complete"
        else:
            health = "nominal"

        return {
            "name": self.name,
            "owner": self.owner.username,
            "members": sorted(u.username for u in self.members),
            "generated_at": now.isoformat(),
            "health": health,
            "progress": round(progress, 3),
            "tasks": {
                "total": total_tasks,
                "open": open_tasks,
                "done": done_tasks,
                "overdue": overdue_tasks,
                "by_owner": dict(sorted(by_owner.items(),
                                        key=lambda kv: -kv[1])),
            },
            "milestones": {
                "total": milestones_total,
                "reached": milestones_reached,
                "overdue": milestones_overdue,
                "next": next_preview,
            },
            "hours": {
                "spent": round(spent, 1),
                "budget": self.budget_hours,
                "usage": budget_usage,
            },
        }
