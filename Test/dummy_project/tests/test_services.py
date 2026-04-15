import pytest

from src.models.task import Task, TaskKind
from src.services.auth_service import AuthService, InvalidCredentials
from src.services.notification_service import NotificationService, Subscriber
from src.services.task_service import TaskService
from src.storage.task_store import TaskStore
from src.storage.user_store import UserStore


class CollectingSubscriber(Subscriber):
    def __init__(self):
        self.events = []

    def handle(self, event):
        self.events.append(event)


def test_auth_register_and_login():
    auth = AuthService(UserStore())
    auth.register("alice", "Str0ng!pass")
    session = auth.login("alice", "Str0ng!pass")
    assert session.user.username == "alice"
    assert auth.whoami(session.token) is not None


def test_auth_wrong_password():
    auth = AuthService(UserStore())
    auth.register("alice", "Str0ng!pass")
    with pytest.raises(InvalidCredentials):
        auth.login("alice", "nope")


def test_task_service_publishes_events():
    tasks = TaskStore()
    notifier = NotificationService()
    sub = CollectingSubscriber()
    notifier.subscribe(sub)

    svc = TaskService(tasks, notifier)
    user = AuthService(UserStore()).register("alice", "Str0ng!pass")
    svc.add(Task(title="t1", owner=user, kind=TaskKind.BUG))
    svc.add(Task(title="t2", owner=user))

    topics = [e.topic for e in sub.events]
    assert "task.created" in topics
    assert len(sub.events) == 2
