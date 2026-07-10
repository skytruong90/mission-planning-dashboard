"""SQLite persistence layer for the Mission Planning Dashboard.

Uses the stdlib sqlite3 module so the project runs with zero database
infrastructure. All writes go through helpers here so the audit trail
stays consistent.
"""

import hashlib
import os
import sqlite3
from contextlib import contextmanager

DB_PATH = os.environ.get("MPD_DB_PATH", os.path.join(os.path.dirname(__file__), "mpd.db"))

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT UNIQUE NOT NULL,
    password_hash TEXT NOT NULL,
    display_name TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('admin', 'planner', 'approver', 'viewer'))
);

CREATE TABLE IF NOT EXISTS tokens (
    token TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS missions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    callsign TEXT NOT NULL,
    objective TEXT NOT NULL,
    aor TEXT NOT NULL,
    priority TEXT NOT NULL CHECK (priority IN ('ROUTINE', 'PRIORITY', 'IMMEDIATE')),
    start_time TEXT NOT NULL,
    end_time TEXT NOT NULL,
    assets TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'DRAFT'
        CHECK (status IN ('DRAFT', 'SUBMITTED', 'APPROVED', 'REJECTED', 'EXECUTED')),
    rejection_reason TEXT NOT NULL DEFAULT '',
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL DEFAULT (datetime('now')),
    actor TEXT NOT NULL,
    role TEXT NOT NULL,
    action TEXT NOT NULL,
    entity TEXT NOT NULL,
    entity_id INTEGER,
    detail TEXT NOT NULL DEFAULT ''
);
"""

_SALT = "mpd-demo-salt"  # demo only; use per-user salts + bcrypt in production


def hash_password(raw: str) -> str:
    return hashlib.sha256((_SALT + raw).encode()).hexdigest()


@contextmanager
def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


SEED_USERS = [
    ("admin", "admin123", "Site Administrator", "admin"),
    ("planner1", "planner123", "MAJ Reyes (Plans)", "planner"),
    ("approver1", "approver123", "COL Whitfield (S3)", "approver"),
    ("viewer1", "viewer123", "Watch Officer", "viewer"),
]

SEED_MISSIONS = [
    ("SABER 21", "Route reconnaissance along MSR Falcon to confirm trafficability.",
     "AO NORTH", "PRIORITY", "2026-07-12T06:00", "2026-07-12T14:00",
     "2x RQ-7 Shadow, 1x route clearance team", "APPROVED", "planner1"),
    ("IRONWOOD 04", "Resupply forward arming and refueling point FARP GATOR.",
     "AO WEST", "ROUTINE", "2026-07-13T09:00", "2026-07-13T17:00",
     "3x CH-47, ground refuel detachment", "SUBMITTED", "planner1"),
    ("NIGHTHAWK 09", "Establish observation post overlooking Objective COBALT.",
     "AO EAST", "IMMEDIATE", "2026-07-11T22:00", "2026-07-12T05:00",
     "1x scout section, 1x JTAC", "DRAFT", "planner1"),
]


def init_db() -> None:
    with get_db() as db:
        db.executescript(SCHEMA)
        if db.execute("SELECT COUNT(*) c FROM users").fetchone()["c"] == 0:
            for username, pw, display, role in SEED_USERS:
                db.execute(
                    "INSERT INTO users (username, password_hash, display_name, role) VALUES (?, ?, ?, ?)",
                    (username, hash_password(pw), display, role),
                )
            for m in SEED_MISSIONS:
                db.execute(
                    """INSERT INTO missions
                       (callsign, objective, aor, priority, start_time, end_time, assets, status, created_by)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    m,
                )
            db.execute(
                "INSERT INTO audit_log (actor, role, action, entity, detail) VALUES (?, ?, ?, ?, ?)",
                ("system", "system", "SEED", "database", "Initialized demo users and missions"),
            )
