"""Entry point that exercises most of the TaskFlow API.

Running ``python main.py`` prints a small demo session that registers
users, creates a project with milestones, adds tasks with tags and
comments, then shows filtering, searching and the Observer event bus
in action.
"""
from datetime import datetime, timedelta

from src.config.settings import Settings
from src.models.project import Milestone, Project
from src.models.task import Checklist, Comment, Tag, Task, TaskKind
from src.models.user import Role, User
from src.services.auth_service import AuthService
from src.services.notification_service import (
    ConsoleSubscriber,
    EmailSubscriber,
    LoggingSubscriber,
    NotificationService,
)
from src.services.task_service import TaskService
from src.storage.task_store import TaskStore
from src.storage.user_store import UserStore
from src.utils.logger import get_logger


def seed_users(auth: AuthService) -> tuple[User, User]:
    alice = auth.register("alice", "p@ssw0rd!", email="alice@example.com", role=Role.ADMIN)
    bob = auth.register("bob", "hunter2!!", email="bob@example.com", role=Role.MEMBER)
    auth.login("alice", "p@ssw0rd!")
    return alice, bob


def seed_project(owner: User, member: User) -> Project:
    project = Project(name="Website Relaunch", owner=owner, description="Q2 rewrite")
    project.add_member(member)
    project.add_milestone(Milestone("Design complete", due=datetime.utcnow() + timedelta(days=30)))
    project.add_milestone(Milestone("Beta launch", due=datetime.utcnow() + timedelta(days=60)))
    return project


def seed_tasks(service: TaskService, project: Project, owner: User, member: User) -> None:
    tags = {"ui": Tag("ui", "#3366ff"), "backend": Tag("backend", "#22aa55")}

    t1 = Task(title="Fix login redirect loop", owner=owner, kind=TaskKind.BUG, priority=1,
              project=project, due_date=datetime.utcnow() + timedelta(days=2))
    t1.add_tag(tags["backend"])
    t1.add_comment(Comment(author=owner, body="Repro on Firefox only."))
    t1.checklist = Checklist(items=[("Reproduce", True), ("Write test", False), ("Patch", False)])

    t2 = Task(title="Redesign settings page", owner=member, kind=TaskKind.FEATURE, priority=3,
              project=project, due_date=datetime.utcnow() + timedelta(days=10))
    t2.add_tag(tags["ui"])

    t3 = Task(title="Upgrade dependencies", owner=owner, kind=TaskKind.CHORE, priority=6,
              project=project, due_date=datetime.utcnow() + timedelta(days=21))

    for t in (t1, t2, t3):
        service.add(t)


def main() -> None:
    settings = Settings.from_defaults()
    log = get_logger("main")
    log.info("Starting %s %s (debug=%s)", settings.app_name, settings.version, settings.debug)

    users = UserStore()
    tasks = TaskStore()

    notifier = NotificationService()
    notifier.subscribe(ConsoleSubscriber(level="INFO"))
    notifier.subscribe(LoggingSubscriber())
    notifier.subscribe(EmailSubscriber("admin@example.com",
                                       topics={"task.created", "task.completed"}))

    auth = AuthService(users, max_failed_attempts=settings.max_failed_attempts)
    service = TaskService(tasks, notifier)

    alice, bob = seed_users(auth)
    project = seed_project(alice, bob)
    seed_tasks(service, project, alice, bob)

    log.info("Open bugs:")
    for t in service.search(kind=TaskKind.BUG, only_open=True):
        log.info("  %s", t)

    log.info("Top-3 by priority:")
    for t in service.top_by_priority(3):
        log.info("  %s", t)

    first = next(iter(tasks.all()))
    service.complete(first)
    log.info("Stats: %s", service.stats())


if __name__ == "__main__":
    main()
