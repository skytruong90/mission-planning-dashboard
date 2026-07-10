# Mission Planning Dashboard

A full-stack mission planning dashboard with role-based workflows, REST API endpoints, and audit logging. Server-side validation catches malformed entries before they reach the database — the class of guardrails that reduces planning data entry errors.

> This is a Training Demo — all mission data is fictional.

## Features

**Role-based workflows.** Four roles with distinct permissions enforced at the API layer, not just hidden in the UI:

| Role | Can do |
|---|---|
| `planner` | Create drafts, edit drafts/rejected missions, submit for approval |
| `approver` | Approve, reject (with reason), mark executed, view audit trail |
| `admin` | Everything, plus delete missions and list users |
| `viewer` | Read-only access to the mission board |

**Approval workflow.** Missions move through a state machine with server-enforced transitions:

```
DRAFT ──submit──▶ SUBMITTED ──approve──▶ APPROVED ──execute──▶ EXECUTED
                      │
                    reject (with reason)
                      ▼
                  REJECTED ──edit──▶ DRAFT
```

Illegal transitions return `409 Conflict`.

**REST API.** Full CRUD plus workflow actions, documented automatically at `/docs` (Swagger UI) and `/redoc`. Bearer-token auth; role checks via FastAPI dependencies.

**Audit logging.** Every login, create, update, workflow transition, and delete writes an immutable `audit_log` row capturing actor, role, action, entity, and a JSON diff of what changed.

**Input validation.** Pydantic validators enforce callsign format (`SABER 21`), known priority levels, ISO 8601 timestamps, and end-after-start time windows, returning field-level error messages the UI surfaces inline.

## Stack

- **Backend:** Python, FastAPI, SQLite (stdlib `sqlite3` — zero database infrastructure)
- **Frontend:** Vanilla HTML/CSS/JS served as static files by the same process
- **Auth:** Opaque bearer tokens; SHA-256 demo password hashing (swap for bcrypt/argon2 in production)

## Quick start

```bash
pip install -r requirements.txt
uvicorn app.main:app --reload
```

Open http://localhost:8000 and sign in with a demo account:

| Username | Password | Role |
|---|---|---|
| `planner1` | `planner123` | planner |
| `approver1` | `approver123` | approver |
| `admin` | `admin123` | admin |
| `viewer1` | `viewer123` | viewer |

The database seeds itself with demo users and missions on first run. Delete `app/mpd.db` to reset.

## Try the workflow

1. Sign in as `planner1`, create a mission, and submit it.
2. Sign out, sign in as `approver1`, and approve or reject it.
3. Open the **Audit trail** tab to see every action recorded with actor, role, and diff.
4. Visit `/docs` to exercise the API.

## API overview

| Method | Endpoint | Roles |
|---|---|---|
| `POST` | `/api/auth/login` | — |
| `GET` | `/api/missions` | any authenticated |
| `POST` | `/api/missions` | planner, admin |
| `PUT` | `/api/missions/{id}` | planner, admin (DRAFT/REJECTED only) |
| `POST` | `/api/missions/{id}/submit` | planner, admin |
| `POST` | `/api/missions/{id}/approve` | approver, admin |
| `POST` | `/api/missions/{id}/reject` | approver, admin |
| `POST` | `/api/missions/{id}/execute` | approver, admin |
| `DELETE` | `/api/missions/{id}` | admin |
| `GET` | `/api/audit` | approver, admin |
| `GET` | `/api/users` | admin |

## Project structure

```
app/
├── main.py        # Routes, workflow state machine, validation
├── auth.py        # Token auth + role-based access dependency
├── database.py    # SQLite schema, seed data, helpers
└── static/        # Frontend (index.html, styles.css, app.js)
```