"""Mission Planning Dashboard — FastAPI application.

Role-based mission planning workflow:

    DRAFT --submit--> SUBMITTED --approve--> APPROVED --execute--> EXECUTED
                          |
                       reject
                          v
                      REJECTED --edit--> DRAFT

Roles: planner (create/edit/submit), approver (approve/reject/execute),
admin (everything, plus user visibility), viewer (read-only).
Every mutation writes an audit_log row.
"""

import json
import re
from datetime import datetime
from typing import Optional, Set, Union

from fastapi import Body, Depends, FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator

from . import auth
from .database import get_db, init_db

app = FastAPI(
    title="Mission Planning Dashboard API",
    description="Role-based mission planning with approval workflow and full audit logging.",
    version="1.0.0",
)

init_db()

PRIORITIES = {"ROUTINE", "PRIORITY", "IMMEDIATE"}
CALLSIGN_RE = re.compile(r"^[A-Z][A-Z ]{1,18}\d{1,3}$")


# ---------------------------------------------------------------- schemas
class LoginRequest(BaseModel):
    username: str
    password: str


class MissionIn(BaseModel):
    """Server-side validation is the error-reduction layer: malformed
    callsigns, unknown priorities, and inverted time windows are rejected
    before they ever reach the database."""

    callsign: str = Field(..., examples=["SABER 21"])
    objective: str = Field(..., min_length=10, max_length=2000)
    aor: str = Field(..., min_length=2, max_length=40)
    priority: str
    start_time: str
    end_time: str
    assets: str = Field(default="", max_length=2000)

    @field_validator("callsign")
    @classmethod
    def callsign_format(cls, v: str) -> str:
        v = v.strip().upper()
        if not CALLSIGN_RE.match(v):
            raise ValueError("Callsign must be UPPERCASE WORDS followed by a number, e.g. 'SABER 21'")
        return v

    @field_validator("priority")
    @classmethod
    def priority_known(cls, v: str) -> str:
        v = v.strip().upper()
        if v not in PRIORITIES:
            raise ValueError(f"Priority must be one of {sorted(PRIORITIES)}")
        return v

    @field_validator("end_time")
    @classmethod
    def window_valid(cls, v: str, info) -> str:
        try:
            end = datetime.fromisoformat(v)
            start = datetime.fromisoformat(info.data.get("start_time", v))
        except ValueError:
            raise ValueError("Times must be ISO 8601, e.g. 2026-07-12T06:00")
        if end <= start:
            raise ValueError("Mission end time must be after start time")
        return v


class RejectRequest(BaseModel):
    reason: str = Field(..., min_length=5, max_length=500)


# ---------------------------------------------------------------- helpers
def write_audit(db, actor: dict, action: str, entity: str, entity_id, detail: Union[dict, str] = ""):
    db.execute(
        "INSERT INTO audit_log (actor, role, action, entity, entity_id, detail) VALUES (?, ?, ?, ?, ?, ?)",
        (
            actor["username"],
            actor["role"],
            action,
            entity,
            entity_id,
            json.dumps(detail) if isinstance(detail, dict) else detail,
        ),
    )


def fetch_mission(db, mission_id: int) -> dict:
    row = db.execute("SELECT * FROM missions WHERE id = ?", (mission_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Mission not found")
    return dict(row)


def transition(mission_id: int, allowed_from: Set[str], new_status: str, user: dict, extra: Optional[dict] = None):
    with get_db() as db:
        mission = fetch_mission(db, mission_id)
        if mission["status"] not in allowed_from:
            raise HTTPException(
                status_code=409,
                detail=f"Cannot move mission from {mission['status']} to {new_status}",
            )
        fields = {"status": new_status, **(extra or {})}
        sets = ", ".join(f"{k} = ?" for k in fields) + ", updated_at = datetime('now')"
        db.execute(f"UPDATE missions SET {sets} WHERE id = ?", (*fields.values(), mission_id))
        write_audit(db, user, new_status, "mission", mission_id,
                    {"from": mission["status"], "to": new_status, **(extra or {})})
        return fetch_mission(db, mission_id)


# ---------------------------------------------------------------- auth routes
@app.post("/api/auth/login", tags=["auth"])
def login(body: LoginRequest):
    session = auth.login(body.username, body.password)
    with get_db() as db:
        write_audit(db, {"username": session["username"], "role": session["role"]},
                    "LOGIN", "session", None)
    return session


# ---------------------------------------------------------------- missions
@app.get("/api/missions", tags=["missions"])
def list_missions(user: dict = Depends(auth.current_user)):
    with get_db() as db:
        rows = db.execute("SELECT * FROM missions ORDER BY updated_at DESC").fetchall()
    return [dict(r) for r in rows]


@app.get("/api/missions/{mission_id}", tags=["missions"])
def get_mission(mission_id: int, user: dict = Depends(auth.current_user)):
    with get_db() as db:
        return fetch_mission(db, mission_id)


@app.post("/api/missions", status_code=201, tags=["missions"])
def create_mission(body: MissionIn, user: dict = Depends(auth.require_roles("planner", "admin"))):
    with get_db() as db:
        cur = db.execute(
            """INSERT INTO missions (callsign, objective, aor, priority, start_time, end_time, assets, created_by)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (body.callsign, body.objective, body.aor, body.priority,
             body.start_time, body.end_time, body.assets, user["username"]),
        )
        write_audit(db, user, "CREATE", "mission", cur.lastrowid, body.model_dump())
        return fetch_mission(db, cur.lastrowid)


@app.put("/api/missions/{mission_id}", tags=["missions"])
def update_mission(mission_id: int, body: MissionIn,
                   user: dict = Depends(auth.require_roles("planner", "admin"))):
    with get_db() as db:
        mission = fetch_mission(db, mission_id)
        if mission["status"] not in ("DRAFT", "REJECTED"):
            raise HTTPException(status_code=409, detail="Only DRAFT or REJECTED missions can be edited")
        changes = {k: v for k, v in body.model_dump().items() if mission.get(k) != v}
        db.execute(
            """UPDATE missions SET callsign=?, objective=?, aor=?, priority=?, start_time=?,
               end_time=?, assets=?, status='DRAFT', rejection_reason='', updated_at=datetime('now')
               WHERE id=?""",
            (body.callsign, body.objective, body.aor, body.priority,
             body.start_time, body.end_time, body.assets, mission_id),
        )
        write_audit(db, user, "UPDATE", "mission", mission_id, {"changed": changes})
        return fetch_mission(db, mission_id)


@app.post("/api/missions/{mission_id}/submit", tags=["workflow"])
def submit_mission(mission_id: int, user: dict = Depends(auth.require_roles("planner", "admin"))):
    return transition(mission_id, {"DRAFT", "REJECTED"}, "SUBMITTED", user)


@app.post("/api/missions/{mission_id}/approve", tags=["workflow"])
def approve_mission(mission_id: int, user: dict = Depends(auth.require_roles("approver", "admin"))):
    return transition(mission_id, {"SUBMITTED"}, "APPROVED", user)


@app.post("/api/missions/{mission_id}/reject", tags=["workflow"])
def reject_mission(mission_id: int, body: RejectRequest,
                   user: dict = Depends(auth.require_roles("approver", "admin"))):
    return transition(mission_id, {"SUBMITTED"}, "REJECTED", user,
                      extra={"rejection_reason": body.reason})


@app.post("/api/missions/{mission_id}/execute", tags=["workflow"])
def execute_mission(mission_id: int, user: dict = Depends(auth.require_roles("approver", "admin"))):
    return transition(mission_id, {"APPROVED"}, "EXECUTED", user)


@app.delete("/api/missions/{mission_id}", status_code=204, tags=["missions"])
def delete_mission(mission_id: int, user: dict = Depends(auth.require_roles("admin",))):
    with get_db() as db:
        mission = fetch_mission(db, mission_id)
        db.execute("DELETE FROM missions WHERE id = ?", (mission_id,))
        write_audit(db, user, "DELETE", "mission", mission_id, {"callsign": mission["callsign"]})


# ---------------------------------------------------------------- audit & users
@app.get("/api/audit", tags=["audit"])
def audit_log(limit: int = 100, user: dict = Depends(auth.require_roles("approver", "admin"))):
    with get_db() as db:
        rows = db.execute("SELECT * FROM audit_log ORDER BY id DESC LIMIT ?", (min(limit, 500),)).fetchall()
    return [dict(r) for r in rows]


@app.get("/api/users", tags=["users"])
def list_users(user: dict = Depends(auth.require_roles("admin",))):
    with get_db() as db:
        rows = db.execute("SELECT username, display_name, role FROM users ORDER BY username").fetchall()
    return [dict(r) for r in rows]


@app.get("/api/me", tags=["auth"])
def whoami(user: dict = Depends(auth.current_user)):
    return user


# ---------------------------------------------------------------- static frontend
app.mount("/static", StaticFiles(directory="app/static"), name="static")


@app.get("/", include_in_schema=False)
def index():
    return FileResponse("app/static/index.html")
