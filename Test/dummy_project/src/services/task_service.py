"""High-level task orchestration service."""
from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta
from typing import Iterable

from ..models.task import Task, TaskKind, TaskStatus
from ..models.user import Permission, User
from ..storage.task_store import TaskStore
from ..utils.dates import days_between
from ..utils.logger import get_logger
from .notification_service import NotificationService


class TaskLimitExceeded(RuntimeError):
    """Raised when a user tries to exceed their task quota."""


class TaskPermissionError(PermissionError):
    """Raised when a user attempts an operation they are not allowed to do."""


class TaskService:
    """Coordinates task mutations, queries and notifications."""

    def __init__(self, tasks: TaskStore, notifier: NotificationService, *,
                 max_tasks_per_user: int = 500,
                 due_soon_window: timedelta = timedelta(days=3)) -> None:
        self._tasks = tasks
        self._notifier = notifier
        self._max_tasks_per_user = max_tasks_per_user
        self._due_soon_window = due_soon_window
        self._log = get_logger("tasks")

    # ------------------------------------------------------------------
    # CRUD
    # ------------------------------------------------------------------
    def add(self, task: Task) -> Task:
        if not isinstance(task, Task):
            raise TypeError("add() expects a Task instance")
        if not task.title or not task.title.strip():
            raise ValueError("task title must be non-empty")
        if not 1 <= task.priority <= 10:
            raise ValueError("task priority must be in [1, 10]")

        owner = task.owner
        if not owner.is_active:
            raise TaskPermissionError(f"{owner} is disabled and cannot own tasks")
        if not owner.has_permission(Permission.CREATE_TASK):
            raise TaskPermissionError(
                f"{owner} lacks the CREATE_TASK permission"
            )

        owned = self._tasks.by_owner(owner)
        if len(owned) >= self._max_tasks_per_user:
            self._log.warning(
                "Task limit reached for %s (%s/%s)",
                owner, len(owned), self._max_tasks_per_user,
            )
            raise TaskLimitExceeded(
                f"{owner.username} has reached the task limit "
                f"({self._max_tasks_per_user})"
            )

        self._tasks.add(task)

        payload = {
            "title": task.title,
            "owner": owner.username,
            "kind": task.kind.value,
            "priority": task.priority,
            "due_in_days": days_between(task.due_date, datetime.utcnow()),
        }
        self._notifier.publish("task.created", payload)
        self._log.info("Added %s (owner=%s, kind=%s)",
                       task, owner.username, task.kind.value)
        return task

    def add_many(self, tasks: Iterable[Task]) -> list[Task]:
        added: list[Task] = []
        failures: list[tuple[Task, Exception]] = []
        for t in tasks:
            try:
                added.append(self.add(t))
            except (TaskLimitExceeded, TaskPermissionError, ValueError) as exc:
                failures.append((t, exc))
                self._log.warning("Skipped %r: %s", t.title, exc)

        if failures:
            self._notifier.publish(
                "task.bulk_partial",
                {"added": len(added), "failed": len(failures)},
            )
        else:
            self._notifier.publish(
                "task.bulk_added", {"count": len(added)}
            )
        return added

    def complete(self, task: Task, actor: User | None = None) -> None:
        actor = actor or task.owner
        if task.status == TaskStatus.DONE:
            self._log.debug("complete() no-op for already-done %s", task)
            return
        if task.status == TaskStatus.CANCELLED:
            raise ValueError("cannot complete a cancelled task")

        unfinished = [i for i, (_, done) in enumerate(task.checklist.items) if not done]
        if unfinished and task.kind != TaskKind.CHORE:
            self._log.info(
                "Completing %s with %d unfinished checklist item(s)",
                task, len(unfinished),
            )

        task.mark_done(actor)

        work_summary = {
            "title": task.title,
            "owner": task.owner.username,
            "actor": actor.username,
            "spent_hours": task.spent_hours,
            "checklist_completion": task.checklist.completion(),
        }
        self._notifier.publish("task.completed", work_summary)

    def reopen(self, task: Task, actor: User) -> None:
        if task.status not in {TaskStatus.DONE, TaskStatus.CANCELLED}:
            raise ValueError("only done/cancelled tasks can be reopened")
        task.reopen(actor)
        self._notifier.publish(
            "task.reopened",
            {"title": task.title, "actor": actor.username},
        )

    def reassign(self, task: Task, actor: User, new_owner: User) -> None:
        if not new_owner.is_active:
            raise TaskPermissionError(f"{new_owner} is disabled")
        if not actor.has_permission(Permission.EDIT_TASK):
            raise TaskPermissionError(f"{actor} cannot reassign tasks")

        if task.owner is new_owner:
            self._log.debug("reassign() no-op: already owned by %s", new_owner)
            return

        new_owner_load = len(self._tasks.by_owner(new_owner))
        if new_owner_load >= self._max_tasks_per_user:
            raise TaskLimitExceeded(
                f"{new_owner.username} has reached the task limit"
            )

        previous_owner = task.owner
        task.reassign(actor, new_owner)
        task.watch(previous_owner)

        self._notifier.publish(
            "task.reassigned",
            {
                "title": task.title,
                "from": previous_owner.username,
                "to": new_owner.username,
                "actor": actor.username,
            },
        )

    # ------------------------------------------------------------------
    # Queries
    # ------------------------------------------------------------------
    def search(self, *,
               text: str | None = None,
               owner: User | None = None,
               kind: TaskKind | None = None,
               status: TaskStatus | None = None,
               only_open: bool = False,
               tag: str | None = None,
               due_within: timedelta | None = None,
               min_priority: int | None = None,
               max_priority: int | None = None) -> list[Task]:
        now = datetime.utcnow()
        needle = text.lower().strip() if text else None
        tag_target = tag.lower().strip() if tag else None

        if min_priority is not None and not 1 <= min_priority <= 10:
            raise ValueError("min_priority must be in [1, 10]")
        if max_priority is not None and not 1 <= max_priority <= 10:
            raise ValueError("max_priority must be in [1, 10]")

        def match(t: Task) -> bool:
            if owner is not None and t.owner is not owner:
                return False
            if kind is not None and t.kind != kind:
                return False
            if status is not None and t.status != status:
                return False
            if only_open and not t.is_open():
                return False
            if min_priority is not None and t.priority < min_priority:
                return False
            if max_priority is not None and t.priority > max_priority:
                return False
            if due_within is not None and t.due_date > now + due_within:
                return False
            if tag_target is not None:
                if not any(tg.name.lower() == tag_target for tg in t.tags):
                    return False
            if needle is not None:
                haystack = f"{t.title} {t.description or ''}".lower()
                if needle not in haystack:
                    return False
            return True

        results = [t for t in self._tasks.all() if match(t)]
        results.sort(key=lambda t: (not t.is_open(), t.priority, t.due_date))
        return results

    def top_by_priority(self, limit: int = 5) -> list[Task]:
        if limit <= 0:
            return []
        open_tasks = [t for t in self._tasks.all() if t.is_open()]
        open_tasks.sort(key=lambda t: (t.priority, t.due_date, t.created_at))
        return open_tasks[:limit]

    def due_soon(self, within: timedelta | None = None) -> list[Task]:
        window = within or self._due_soon_window
        cutoff = datetime.utcnow() + window
        upcoming = [
            t for t in self._tasks.all()
            if t.is_open() and t.due_date <= cutoff
        ]
        upcoming.sort(key=lambda t: t.due_date)
        return upcoming

    def overdue(self) -> list[Task]:
        now = datetime.utcnow()
        items = [t for t in self._tasks.all() if t.is_overdue(now)]
        items.sort(key=lambda t: (t.due_date, t.priority))
        return items

    # ------------------------------------------------------------------
    # Aggregates
    # ------------------------------------------------------------------
    def stats(self) -> dict[str, object]:
        all_tasks = list(self._tasks.all())
        total = len(all_tasks)
        counts = self._tasks.count_by_status()
        kinds = Counter(t.kind.value for t in all_tasks)

        open_count = sum(
            c for s, c in counts.items()
            if s not in {TaskStatus.DONE, TaskStatus.CANCELLED}
        )
        overdue_count = sum(1 for t in all_tasks if t.is_overdue())
        due_soon_count = len(self.due_soon())

        priorities = [t.priority for t in all_tasks if t.is_open()]
        avg_priority = sum(priorities) / len(priorities) if priorities else 0.0

        hours_spent = sum(t.spent_hours for t in all_tasks)
        hours_remaining = sum(
            (t.remaining_hours() or 0.0) for t in all_tasks if t.is_open()
        )

        return {
            "total": total,
            "open": open_count,
            "done": counts[TaskStatus.DONE],
            "cancelled": counts[TaskStatus.CANCELLED],
            "overdue": overdue_count,
            "due_soon": due_soon_count,
            "avg_open_priority": round(avg_priority, 2),
            "hours_spent": round(hours_spent, 1),
            "hours_remaining": round(hours_remaining, 1),
            "by_kind": dict(kinds),
            "by_status": {s.value: c for s, c in counts.items()},
        }

    def workload(self) -> dict[str, int]:
        workload: Counter[str] = Counter()
        for t in self._tasks.all():
            if t.is_open():
                workload[t.owner.username] += 1
        return dict(workload.most_common())

    # ------------------------------------------------------------------
    # Planning helpers
    # ------------------------------------------------------------------
    def plan_sprint(self, *,
                    capacity_hours: float,
                    team: Iterable[User] | None = None,
                    bias: str = "priority") -> dict[str, object]:
        """Pick a set of open tasks that fits inside ``capacity_hours``.

        The algorithm walks the backlog in order of (priority, due_date)
        by default, or (due_date, priority) when ``bias='deadline'``,
        skipping tasks whose owner is not in ``team`` when that filter
        is provided.  Tasks without an estimate fall back to a default
        of 4 hours.
        """
        if capacity_hours <= 0:
            raise ValueError("capacity_hours must be positive")
        if bias not in {"priority", "deadline"}:
            raise ValueError("bias must be 'priority' or 'deadline'")

        allowed_usernames: set[str] | None = None
        if team is not None:
            allowed_usernames = {u.username for u in team}
            if not allowed_usernames:
                raise ValueError("team must contain at least one user")

        candidates = [t for t in self._tasks.all() if t.is_open()]
        if allowed_usernames is not None:
            candidates = [
                t for t in candidates
                if t.owner.username in allowed_usernames
            ]

        if bias == "priority":
            candidates.sort(key=lambda t: (t.priority, t.due_date, t.created_at))
        else:
            candidates.sort(key=lambda t: (t.due_date, t.priority, t.created_at))

        default_estimate = 4.0
        picked: list[Task] = []
        skipped_capacity: list[Task] = []
        per_owner: Counter[str] = Counter()
        total_cost = 0.0

        for task in candidates:
            cost = (
                task.estimate_hours
                if task.estimate_hours is not None
                else default_estimate
            )
            if total_cost + cost > capacity_hours:
                skipped_capacity.append(task)
                continue
            picked.append(task)
            per_owner[task.owner.username] += 1
            total_cost += cost

        coverage = (
            total_cost / capacity_hours if capacity_hours else 0.0
        )

        return {
            "bias": bias,
            "capacity_hours": round(capacity_hours, 1),
            "planned_hours": round(total_cost, 1),
            "coverage": round(coverage, 3),
            "picked": picked,
            "picked_titles": [t.title for t in picked],
            "owner_counts": dict(per_owner),
            "skipped_capacity": len(skipped_capacity),
        }

    def weekly_report(self, *, now: datetime | None = None) -> dict[str, object]:
        """Build a weekly summary for the current backlog.

        Combines stats, workload, overdue items and the top-priority
        open tasks into one payload suitable for an email digest.
        """
        now = now or datetime.utcnow()
        stats = self.stats()
        workload = self.workload()

        overdue_items = self.overdue()
        overdue_preview = [
            {
                "title": t.title,
                "owner": t.owner.username,
                "days_late": max((now - t.due_date).days, 0),
                "priority": t.priority,
            }
            for t in overdue_items[:10]
        ]

        due_soon_items = self.due_soon()
        due_soon_preview = [
            {
                "title": t.title,
                "owner": t.owner.username,
                "days_left": max((t.due_date - now).days, 0),
                "priority": t.priority,
            }
            for t in due_soon_items[:10]
        ]

        top = self.top_by_priority(5)
        top_preview = [
            {
                "title": t.title,
                "owner": t.owner.username,
                "priority": t.priority,
                "status": t.status.value,
            }
            for t in top
        ]

        risk_score = 0
        risk_score += min(stats["overdue"], 20) * 3
        risk_score += min(stats["due_soon"], 20)
        if stats["open"] and stats["avg_open_priority"] <= 3:
            risk_score += 10

        return {
            "generated_at": now.isoformat(),
            "stats": stats,
            "workload": workload,
            "overdue_preview": overdue_preview,
            "due_soon_preview": due_soon_preview,
            "top_priority": top_preview,
            "risk_score": risk_score,
        }
