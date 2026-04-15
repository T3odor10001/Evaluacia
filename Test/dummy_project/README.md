# TaskFlow — Dummy Task Management App

A medium-sized Python project used as a fixture for documentation
generation, class-diagram extraction, dependency-graph analysis, and
design-pattern recognition tools.

This project intentionally uses **exactly one** design pattern — the
**Observer** pattern in [`src/services/notification_service.py`](src/services/notification_service.py).
Everything else is plain, idiomatic Python: dataclasses, enums,
storage classes, services, and validation helpers.

## Features
- User accounts with roles and permissions
- Session-based authentication with lockout on failed attempts
- Projects, milestones, tasks, tags, comments, checklists
- In-memory stores with indexing, filtering, pagination and search
- Task history / audit trail
- Event bus (Observer) broadcasting changes to subscribers
- Structured validation utilities

## Layout
```
dummy_project/
    main.py
    setup.py
    requirements.txt
    src/
        config/            application settings
        models/            domain entities
        storage/           in-memory stores with indexes
        services/          auth, task, notification
        utils/             validators, dates, text helpers
    tests/                 pytest suite
```

## Quick start
```bash
pip install -r requirements.txt
python main.py
pytest
```
