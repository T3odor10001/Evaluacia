from datetime import datetime, timedelta

from src.models.task import Checklist, Task, TaskKind, TaskStatus
from src.models.user import Role, User


def make_user(name: str = "bob") -> User:
    return User(username=name, password_hash="x", email=f"{name}@example.com")


def test_task_defaults():
    u = make_user()
    t = Task(title="hello", owner=u)
    assert t.priority == 5
    assert t.status == TaskStatus.OPEN
    assert t.is_open()
    assert not t.is_overdue()


def test_task_history_and_status():
    actor = make_user("alice")
    owner = make_user("bob")
    t = Task(title="x", owner=owner, kind=TaskKind.BUG)
    t.set_priority(actor, 2)
    t.mark_done(actor)
    assert t.status == TaskStatus.DONE
    assert not t.is_open()
    assert [h.field_name for h in t.history] == ["priority", "status"]


def test_checklist_completion():
    c = Checklist()
    c.add("a"); c.add("b"); c.add("c")
    c.toggle(0)
    assert round(c.completion(), 2) == 0.33


def test_overdue():
    u = make_user()
    t = Task(title="x", owner=u, due_date=datetime.utcnow() - timedelta(days=1))
    assert t.is_overdue()


def test_user_permissions():
    u = User(username="boss", password_hash="x", role=Role.MANAGER)
    assert u.has_permission(u.permissions().__iter__().__next__())
