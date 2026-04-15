"""Notification event bus — the single Observer implementation in the project.

Subscribers register with :class:`NotificationService` and receive
callbacks whenever an event is published.  Each subscriber can narrow
down the events it's interested in via a ``topics`` filter.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Iterable

from ..utils.logger import get_logger


@dataclass
class Event:
    """An event broadcast to subscribers."""

    topic: str
    payload: dict[str, Any]
    published_at: datetime = field(default_factory=datetime.utcnow)
    sequence: int = 0

    def matches_prefix(self, prefix: str) -> bool:
        if not prefix:
            return True
        return self.topic == prefix or self.topic.startswith(prefix + ".")


class Subscriber(ABC):
    """Observer interface: something that can react to an event."""

    topics: frozenset[str] | None = None

    def is_interested(self, event: Event) -> bool:
        if self.topics is None:
            return True
        if event.topic in self.topics:
            return True
        for pattern in self.topics:
            if pattern.endswith(".*") and event.matches_prefix(pattern[:-2]):
                return True
        return False

    @abstractmethod
    def handle(self, event: Event) -> None:
        ...


class ConsoleSubscriber(Subscriber):
    """Prints a line to stdout for every event it sees."""

    def __init__(self, level: str = "INFO", topics: Iterable[str] | None = None) -> None:
        self.level = level.upper()
        self.topics = frozenset(topics) if topics else None
        self._seen = 0

    def handle(self, event: Event) -> None:
        self._seen += 1
        stamp = event.published_at.strftime("%H:%M:%S")
        payload_parts: list[str] = []
        for key, value in event.payload.items():
            text = repr(value) if isinstance(value, str) else str(value)
            payload_parts.append(f"{key}={text}")
        formatted = ", ".join(payload_parts) if payload_parts else "(no payload)"
        print(f"[{stamp}] {self.level} {event.topic} :: {formatted}")

    @property
    def seen(self) -> int:
        return self._seen


class LoggingSubscriber(Subscriber):
    """Forwards every event to the stdlib logger."""

    def __init__(self, topics: Iterable[str] | None = None, *,
                 logger_name: str = "events") -> None:
        self.topics = frozenset(topics) if topics else None
        self._log = get_logger(logger_name)
        self._by_topic: Counter[str] = Counter()

    def handle(self, event: Event) -> None:
        self._by_topic[event.topic] += 1
        if event.topic.endswith(".error") or event.topic.endswith(".failed"):
            self._log.error("%s %s", event.topic, event.payload)
        elif event.topic.endswith(".warning"):
            self._log.warning("%s %s", event.topic, event.payload)
        else:
            self._log.info("%s %s", event.topic, event.payload)

    def topic_totals(self) -> dict[str, int]:
        return dict(self._by_topic)


class EmailSubscriber(Subscriber):
    """Pretends to send an email for interesting events."""

    def __init__(self, address: str, topics: Iterable[str] | None = None, *,
                 batch_threshold: int = 3) -> None:
        if "@" not in address:
            raise ValueError(f"invalid email address: {address!r}")
        self.address = address
        self.topics = frozenset(topics) if topics else None
        self._log = get_logger("email")
        self._sent: list[Event] = []
        self._pending: list[Event] = []
        self._batch_threshold = batch_threshold

    def handle(self, event: Event) -> None:
        self._pending.append(event)
        if len(self._pending) >= self._batch_threshold:
            self.flush()

    def flush(self) -> None:
        if not self._pending:
            return
        lines = [
            f"- {e.topic} @ {e.published_at.isoformat()} :: {e.payload}"
            for e in self._pending
        ]
        body = "\n".join(lines)
        self._log.info("Email to %s (%d event(s)):\n%s",
                       self.address, len(self._pending), body)
        self._sent.extend(self._pending)
        self._pending.clear()

    @property
    def sent(self) -> list[Event]:
        return list(self._sent)


class NotificationService:
    """Publishes events to a set of subscribers."""

    def __init__(self, *, history_limit: int = 1000) -> None:
        if history_limit < 1:
            raise ValueError("history_limit must be >= 1")
        self._subs: list[Subscriber] = []
        self._history: list[Event] = []
        self._history_limit = history_limit
        self._muted: set[str] = set()
        self._sequence = 0
        self._log = get_logger("notify")

    # ------------------------------------------------------------------
    # Subscription management
    # ------------------------------------------------------------------
    def subscribe(self, sub: Subscriber) -> None:
        if not isinstance(sub, Subscriber):
            raise TypeError("subscribe() expects a Subscriber instance")
        if sub in self._subs:
            self._log.debug("Subscriber %s already registered",
                            type(sub).__name__)
            return
        self._subs.append(sub)
        self._log.debug("Subscribed %s (total=%d)",
                        type(sub).__name__, len(self._subs))

    def unsubscribe(self, sub: Subscriber) -> bool:
        try:
            self._subs.remove(sub)
        except ValueError:
            return False
        self._log.debug("Unsubscribed %s (total=%d)",
                        type(sub).__name__, len(self._subs))
        return True

    def subscriber_count(self) -> int:
        return len(self._subs)

    # ------------------------------------------------------------------
    # Mute control
    # ------------------------------------------------------------------
    def mute(self, topic: str) -> None:
        if not topic:
            raise ValueError("topic must be non-empty")
        self._muted.add(topic)

    def unmute(self, topic: str) -> None:
        self._muted.discard(topic)

    def is_muted(self, topic: str) -> bool:
        if topic in self._muted:
            return True
        for muted in self._muted:
            if muted.endswith(".*") and topic.startswith(muted[:-2] + "."):
                return True
        return False

    # ------------------------------------------------------------------
    # Publish
    # ------------------------------------------------------------------
    def publish(self, topic: str, payload: dict[str, Any]) -> Event:
        if not topic or not isinstance(topic, str):
            raise ValueError("topic must be a non-empty string")

        self._sequence += 1
        event = Event(
            topic=topic,
            payload=dict(payload) if payload else {},
            sequence=self._sequence,
        )

        self._history.append(event)
        if len(self._history) > self._history_limit:
            drop = len(self._history) - self._history_limit
            del self._history[:drop]

        if self.is_muted(topic):
            self._log.debug("Skipping muted topic %s", topic)
            return event

        delivered = 0
        for sub in list(self._subs):
            if not sub.is_interested(event):
                continue
            try:
                sub.handle(event)
                delivered += 1
            except Exception as exc:
                self._log.exception(
                    "Subscriber %s failed on %s: %s",
                    type(sub).__name__, topic, exc,
                )
        self._log.debug("Published %s to %d subscriber(s)", topic, delivered)
        return event

    def flush_all(self) -> None:
        for sub in self._subs:
            flush = getattr(sub, "flush", None)
            if callable(flush):
                try:
                    flush()
                except Exception as exc:
                    self._log.exception("Flush failed for %s: %s",
                                        type(sub).__name__, exc)

    def replay(self, sub: Subscriber, topic: str | None = None) -> int:
        delivered = 0
        for event in self._history:
            if topic is not None and event.topic != topic:
                continue
            if sub.is_interested(event):
                sub.handle(event)
                delivered += 1
        return delivered

    def history(self, topic: str | None = None) -> list[Event]:
        if topic is None:
            return list(self._history)
        if topic.endswith(".*"):
            prefix = topic[:-2]
            return [e for e in self._history if e.matches_prefix(prefix)]
        return [e for e in self._history if e.topic == topic]

    def topic_counts(self) -> dict[str, int]:
        counts: Counter[str] = Counter(e.topic for e in self._history)
        return dict(counts)

    def build_digest(self, *,
                     since: datetime | None = None,
                     topics: Iterable[str] | None = None,
                     max_events: int = 20) -> dict[str, object]:
        """Summarise recent events into a compact digest.

        Groups events by topic prefix (``task.*`` style), counts them,
        picks out a handful of the most recent ones and computes a
        cadence indicator — events per minute over the window.
        """
        if max_events < 1:
            raise ValueError("max_events must be >= 1")

        cutoff = since
        topic_filter: set[str] | None = None
        if topics is not None:
            topic_filter = {t for t in topics if t}
            if not topic_filter:
                topic_filter = None

        selected: list[Event] = []
        for event in self._history:
            if cutoff is not None and event.published_at < cutoff:
                continue
            if topic_filter is not None:
                matched = False
                for pattern in topic_filter:
                    if pattern == event.topic:
                        matched = True
                        break
                    if pattern.endswith(".*") and event.matches_prefix(pattern[:-2]):
                        matched = True
                        break
                if not matched:
                    continue
            selected.append(event)

        by_prefix: dict[str, int] = {}
        by_topic: Counter[str] = Counter()
        for event in selected:
            by_topic[event.topic] += 1
            prefix = event.topic.split(".", 1)[0]
            by_prefix[prefix] = by_prefix.get(prefix, 0) + 1

        recent = sorted(
            selected, key=lambda e: e.published_at, reverse=True,
        )[:max_events]
        recent_preview = [
            {
                "seq": event.sequence,
                "topic": event.topic,
                "at": event.published_at.isoformat(),
                "payload": dict(event.payload),
            }
            for event in recent
        ]

        if selected:
            span = (
                selected[-1].published_at - selected[0].published_at
            ).total_seconds() / 60.0
            cadence = len(selected) / span if span > 0 else float(len(selected))
        else:
            cadence = 0.0

        return {
            "window_start": cutoff.isoformat() if cutoff else None,
            "total_events": len(selected),
            "by_prefix": by_prefix,
            "by_topic": dict(by_topic.most_common()),
            "recent": recent_preview,
            "events_per_minute": round(cadence, 2),
        }
