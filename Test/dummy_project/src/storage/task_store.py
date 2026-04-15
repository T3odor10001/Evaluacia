"""In-memory task storage with filtering, paging and search."""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Callable, Iterable, Iterator

from ..models.task import Task, TaskKind, TaskStatus
from ..models.user import User


class TaskStore:
    """Keyed collection of tasks with a few helpful query methods."""

    def __init__(self) -> None:
        self._tasks: dict[str, Task] = {}
        self._task_ids: dict[int, str] = {}
        self._owner_index: dict[str, set[str]] = {}

    # ------------------------------------------------------------------
    # Writes
    # ------------------------------------------------------------------
    def _key_for(self, task: Task) -> str:
        pid = id(task)
        if pid not in self._task_ids:
            self._task_ids[pid] = uuid.uuid4().hex
        return self._task_ids[pid]

    def add(self, task: Task) -> str:
        if not isinstance(task, Task):
            raise TypeError("add() expects a Task")
        if not task.title or not task.title.strip():
            raise ValueError("task title must be non-empty")

        key = self._key_for(task)
        if key in self._tasks:
            # Already stored — keep it consistent but refresh indexes.
            pass
        self._tasks[key] = task

        owner_key = task.owner.username.lower()
        self._owner_index.setdefault(owner_key, set()).add(key)
        return key

    def remove(self, key: str) -> Task | None:
        task = self._tasks.pop(key, None)
        if task is None:
            return None
        owner_key = task.owner.username.lower()
        bucket = self._owner_index.get(owner_key)
        if bucket is not None:
            bucket.discard(key)
            if not bucket:
                del self._owner_index[owner_key]
        return task

    def clear(self) -> None:
        self._tasks.clear()
        self._task_ids.clear()
        self._owner_index.clear()

    def reindex(self) -> None:
        """Rebuild indexes — useful after bulk owner changes."""
        self._owner_index.clear()
        for key, task in self._tasks.items():
            owner_key = task.owner.username.lower()
            self._owner_index.setdefault(owner_key, set()).add(key)

    # ------------------------------------------------------------------
    # Reads
    # ------------------------------------------------------------------
    def get(self, key: str) -> Task | None:
        return self._tasks.get(key)

    def all(self) -> Iterable[Task]:
        return list(self._tasks.values())

    def __len__(self) -> int:
        return len(self._tasks)

    def __iter__(self) -> Iterator[Task]:
        return iter(self._tasks.values())

    # ------------------------------------------------------------------
    # Queries
    # ------------------------------------------------------------------
    def by_owner(self, user: User) -> list[Task]:
        keys = self._owner_index.get(user.username.lower(), set())
        tasks = [self._tasks[k] for k in keys if k in self._tasks]
        tasks.sort(key=lambda t: (t.priority, t.due_date))
        return tasks

    def by_status(self, status: TaskStatus) -> list[Task]:
        if not isinstance(status, TaskStatus):
            raise TypeError("status must be a TaskStatus")
        return [t for t in self._tasks.values() if t.status == status]

    def by_kind(self, kind: TaskKind) -> list[Task]:
        if not isinstance(kind, TaskKind):
            raise TypeError("kind must be a TaskKind")
        return [t for t in self._tasks.values() if t.kind == kind]

    def overdue(self, now: datetime | None = None) -> list[Task]:
        now = now or datetime.utcnow()
        items = [t for t in self._tasks.values() if t.is_overdue(now)]
        items.sort(key=lambda t: (t.due_date, t.priority))
        return items

    def search_text(self, needle: str) -> list[Task]:
        q = needle.lower().strip() if needle else ""
        if not q:
            return []
        results: list[Task] = []
        for t in self._tasks.values():
            haystack = t.title.lower()
            if q in haystack:
                results.append(t)
                continue
            if t.description and q in t.description.lower():
                results.append(t)
                continue
            if any(q in tag.name.lower() for tag in t.tags):
                results.append(t)
        results.sort(key=lambda t: (not t.is_open(), t.priority))
        return results

    def filter(self, predicate: Callable[[Task], bool]) -> list[Task]:
        if not callable(predicate):
            raise TypeError("predicate must be callable")
        return [t for t in self._tasks.values() if predicate(t)]

    def page(self, offset: int = 0, limit: int = 20,
             predicate: Callable[[Task], bool] | None = None,
             sort_key: Callable[[Task], object] | None = None,
             reverse: bool = False) -> list[Task]:
        if offset < 0:
            raise ValueError("offset must be >= 0")
        if limit < 0:
            raise ValueError("limit must be >= 0")
        if limit == 0:
            return []

        items = list(self._tasks.values())
        if predicate is not None:
            items = [t for t in items if predicate(t)]
        if sort_key is not None:
            items.sort(key=sort_key, reverse=reverse)
        return items[offset: offset + limit]

    def count_by_status(self) -> dict[TaskStatus, int]:
        counts: dict[TaskStatus, int] = {s: 0 for s in TaskStatus}
        for t in self._tasks.values():
            counts[t.status] += 1
        return counts

    def count_by_owner(self) -> dict[str, int]:
        return {owner: len(keys) for owner, keys in self._owner_index.items()}

    # ------------------------------------------------------------------
    # Analytics / bulk
    # ------------------------------------------------------------------
    def distribution_report(self, now: datetime | None = None) -> dict[str, object]:
        """Build a broad distribution report across the whole store.

        Breaks tasks down by status, kind, owner, priority bucket and
        due-date bucket, and computes simple health indicators like the
        ratio of overdue tasks and the average priority of open work.
        """
        now = now or datetime.utcnow()
        tasks = list(self._tasks.values())
        total = len(tasks)

        status_counts: dict[str, int] = {s.value: 0 for s in TaskStatus}
        kind_counts: dict[str, int] = {k.value: 0 for k in TaskKind}
        owner_counts: dict[str, int] = {}
        priority_buckets: dict[str, int] = {
            "critical": 0,  # 1-2
            "high": 0,      # 3-4
            "normal": 0,    # 5-6
            "low": 0,       # 7-8
            "trivial": 0,   # 9-10
        }
        due_buckets: dict[str, int] = {
            "overdue": 0,
            "today": 0,
            "this_week": 0,
            "this_month": 0,
            "later": 0,
            "no_date": 0,
        }

        open_priorities: list[int] = []
        total_estimate = 0.0
        total_spent = 0.0

        for task in tasks:
            status_counts[task.status.value] += 1
            kind_counts[task.kind.value] += 1
            owner_counts[task.owner.username] = (
                owner_counts.get(task.owner.username, 0) + 1
            )

            if 1 <= task.priority <= 2:
                priority_buckets["critical"] += 1
            elif 3 <= task.priority <= 4:
                priority_buckets["high"] += 1
            elif 5 <= task.priority <= 6:
                priority_buckets["normal"] += 1
            elif 7 <= task.priority <= 8:
                priority_buckets["low"] += 1
            else:
                priority_buckets["trivial"] += 1

            if task.due_date is None:
                due_buckets["no_date"] += 1
            else:
                delta_days = (task.due_date - now).days
                if task.is_overdue(now):
                    due_buckets["overdue"] += 1
                elif delta_days <= 0:
                    due_buckets["today"] += 1
                elif delta_days <= 7:
                    due_buckets["this_week"] += 1
                elif delta_days <= 30:
                    due_buckets["this_month"] += 1
                else:
                    due_buckets["later"] += 1

            if task.is_open():
                open_priorities.append(task.priority)
            if task.estimate_hours is not None:
                total_estimate += task.estimate_hours
            total_spent += task.spent_hours

        avg_open_priority = (
            sum(open_priorities) / len(open_priorities)
            if open_priorities else 0.0
        )
        overdue_ratio = (
            due_buckets["overdue"] / total if total else 0.0
        )

        return {
            "total": total,
            "status": status_counts,
            "kind": kind_counts,
            "owner": dict(sorted(owner_counts.items(),
                                 key=lambda kv: -kv[1])),
            "priority": priority_buckets,
            "due": due_buckets,
            "avg_open_priority": round(avg_open_priority, 2),
            "overdue_ratio": round(overdue_ratio, 3),
            "total_estimate_hours": round(total_estimate, 1),
            "total_spent_hours": round(total_spent, 1),
        }

    def bulk_import(self, tasks: Iterable[Task], *,
                    skip_invalid: bool = True) -> dict[str, object]:
        """Bulk-add tasks, collecting per-record errors.

        Returns a report describing how many records were imported,
        how many were skipped, and why.  When ``skip_invalid`` is
        ``False`` the first problem aborts the import and any tasks
        added so far are rolled back.
        """
        imported: list[str] = []
        skipped: list[dict[str, str]] = []
        seen_titles: set[str] = set()

        for index, task in enumerate(tasks):
            reason: str | None = None

            if not isinstance(task, Task):
                reason = "not a Task instance"
            elif not task.title or not task.title.strip():
                reason = "empty title"
            elif not 1 <= task.priority <= 10:
                reason = f"invalid priority: {task.priority}"
            elif task.owner is None or not getattr(task.owner, "username", ""):
                reason = "missing owner"
            else:
                normalized = task.title.strip().lower()
                if normalized in seen_titles:
                    reason = f"duplicate title in batch: {task.title!r}"
                else:
                    seen_titles.add(normalized)

            if reason is not None:
                record = {
                    "index": str(index),
                    "title": getattr(task, "title", "") or "",
                    "reason": reason,
                }
                if skip_invalid:
                    skipped.append(record)
                    continue
                # Roll back previously imported keys on hard failure.
                for key in imported:
                    self.remove(key)
                raise ValueError(
                    f"bulk_import aborted at index {index}: {reason}"
                )

            try:
                key = self.add(task)
            except (TypeError, ValueError) as exc:
                skipped.append({
                    "index": str(index),
                    "title": task.title,
                    "reason": f"add() failed: {exc}",
                })
                continue
            imported.append(key)

        return {
            "imported": len(imported),
            "skipped": len(skipped),
            "keys": imported,
            "failures": skipped,
        }
