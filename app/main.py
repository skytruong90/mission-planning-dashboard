"""Mission Planning Dashboard — FastAPI application.

Role-based mission planning workflow:

    DRAFT --submit--> SUBMITTED --approve--> APPROVED --execute--> EXECUTED
                          |
                       reject
                          v
                      REJECTED --edit--> DRAFT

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

# This creates the FastAPI app and powers the auto-generated docs at /docs.
app = FastAPI(
    title="Mission Planning Dashboard API",
    description="Role-based mission planning with approval workflow and full audit logging.",
    version="1.0.0",
)

# This creates the tables and seeds demo data the first time the server starts.
init_db()

# This lists the only priority values the API will accept.
PRIORITIES = {"ROUTINE", "PRIORITY", "IMMEDIATE"}
# This pattern enforces the callsign format: uppercase words followed by a number.
CALLSIGN_RE = re.compile(r"^[A-Z][A-Z ]{1,18}\d{1,3}$")


# ---------------------------------------------------------------- schemas
class LoginRequest(BaseModel):
    """This model defines the shape of the login request body."""
    username: str
    password: str


class MissionIn(BaseModel):
    """Server-side validation is the error-reduction layer."""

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
        """This method normalizes the callsign and rejects bad formats."""
        v = v.strip().upper()
        if not CALLSIGN_RE.match(v):
            raise ValueError("Callsign must be UPPERCASE WORDS followed by a number, e.g. 'SABER 21'")
        return v

    @field_validator("priority")
    @classmethod
    def priority_known(cls, v: str) -> str:
        """This method rejects any priority that is not on the allowed list."""
        v = v.strip().upper()
        if v not in PRIORITIES:
            raise ValueError(f"Priority must be one of {sorted(PRIORITIES)}")
        return v

    @field_validator("end_time")
    @classmethod
    def window_valid(cls, v: str, info) -> str:
        """This method checks that both times parse and the end comes after the start."""
        try:
            end = datetime.fromisoformat(v)
            start = datetime.fromisoformat(info.data.get("start_time", v))
        except ValueError:
            raise ValueError("Times must be ISO 8601, e.g. 2026-07-12T06:00")
        if end <= start:
            raise ValueError("Mission end time must be after start time")
        return v


class RejectRequest(BaseModel):
    """This model requires a written reason whenever a mission is rejected."""
    reason: str = Field(..., min_length=5, max_length=500)


# ---------------------------------------------------------------- helpers
def write_audit(db, actor: dict, action: str, entity: str, entity_id, detail: Union[dict, str] = ""):
    """This method records who did what to which record in the audit log."""
    db.execute(
        "INSERT INTO audit_log (actor, role, action, entity, entity_id, detail) VALUES (?, ?, ?, ?, ?, ?)",
        (
            actor["username"],
            actor["role"],
            action,
            entity,
            entity_id,
            # This stores dict details as JSON so the diff is readable later.
            json.dumps(detail) if isinstance(detail, dict) else detail,
        ),
    )


def fetch_mission(db, mission_id: int) -> dict:
    """This method loads one mission or returns 404 if the id does not exist."""
    row = db.execute("SELECT * FROM missions WHERE id = ?", (mission_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Mission not found")
    return dict(row)


def transition(mission_id: int, allowed_from: Set[str], new_status: str, user: dict, extra: Optional[dict] = None):
    """This method moves a mission to a new status and enforces the state machine."""
    with get_db() as db:
        mission = fetch_mission(db, mission_id)
        # This blocks illegal moves, e.g. approving a mission that was never submitted.
        if mission["status"] not in allowed_from:
            raise HTTPException(
                status_code=409,
                detail=f"Cannot move mission from {mission['status']} to {new_status}",
            )
        # This builds the UPDATE statement from the new status plus any extra fields.
        fields = {"status": new_status, **(extra or {})}
        sets = ", ".join(f"{k} = ?" for k in fields) + ", updated_at = datetime('now')"
        db.execute(f"UPDATE missions SET {sets} WHERE id = ?", (*fields.values(), mission_id))
        # This records the transition with its from/to states in the audit log.
        write_audit(db, user, new_status, "mission", mission_id,
                    {"from": mission["status"], "to": new_status, **(extra or {})})
        return fetch_mission(db, mission_id)


# ---------------------------------------------------------------- auth routes
@app.post("/api/auth/login", tags=["auth"])
def login(body: LoginRequest):
    """This endpoint exchanges credentials for a session token."""
    session = auth.login(body.username, body.password)
    # This records every successful login in the audit trail.
    with get_db() as db:
        write_audit(db, {"username": session["username"], "role": session["role"]},
                    "LOGIN", "session", None)
    return session


# ---------------------------------------------------------------- missions
@app.get("/api/missions", tags=["missions"])
def list_missions(user: dict = Depends(auth.current_user)):
    """This endpoint returns all missions, newest activity first."""
    with get_db() as db:
        rows = db.execute("SELECT * FROM missions ORDER BY updated_at DESC").fetchall()
    return [dict(r) for r in rows]


@app.get("/api/missions/{mission_id}", tags=["missions"])
def get_mission(mission_id: int, user: dict = Depends(auth.current_user)):
    """This endpoint returns one mission by id."""
    with get_db() as db:
        return fetch_mission(db, mission_id)


@app.post("/api/missions", status_code=201, tags=["missions"])
def create_mission(body: MissionIn, user: dict = Depends(auth.require_roles("planner", "admin"))):
    """This endpoint creates a new mission in DRAFT status; planners and admins only."""
    with get_db() as db:
        cur = db.execute(
            """INSERT INTO missions (callsign, objective, aor, priority, start_time, end_time, assets, created_by)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (body.callsign, body.objective, body.aor, body.priority,
             body.start_time, body.end_time, body.assets, user["username"]),
        )
        # This logs the full submitted payload so the audit trail shows the original entry.
        write_audit(db, user, "CREATE", "mission", cur.lastrowid, body.model_dump())
        return fetch_mission(db, cur.lastrowid)


@app.put("/api/missions/{mission_id}", tags=["missions"])
def update_mission(mission_id: int, body: MissionIn,
                   user: dict = Depends(auth.require_roles("planner", "admin"))):
    """This endpoint edits a mission and sends it back to DRAFT for re-approval."""
    with get_db() as db:
        mission = fetch_mission(db, mission_id)
        # This blocks edits once a mission is in review, approved, or executed.
        if mission["status"] not in ("DRAFT", "REJECTED"):
            raise HTTPException(status_code=409, detail="Only DRAFT or REJECTED missions can be edited")
        # This captures only the fields that actually changed, for the audit log.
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
    """This endpoint sends a draft or rejected mission to the approver's queue."""
    return transition(mission_id, {"DRAFT", "REJECTED"}, "SUBMITTED", user)


@app.post("/api/missions/{mission_id}/approve", tags=["workflow"])
def approve_mission(mission_id: int, user: dict = Depends(auth.require_roles("approver", "admin"))):
    """This endpoint approves a submitted mission; approvers and admins only."""
    return transition(mission_id, {"SUBMITTED"}, "APPROVED", user)


@app.post("/api/missions/{mission_id}/reject", tags=["workflow"])
def reject_mission(mission_id: int, body: RejectRequest,
                   user: dict = Depends(auth.require_roles("approver", "admin"))):
    """This endpoint rejects a submitted mission and records the reason for the planner."""
    return transition(mission_id, {"SUBMITTED"}, "REJECTED", user,
                      extra={"rejection_reason": body.reason})


@app.post("/api/missions/{mission_id}/execute", tags=["workflow"])
def execute_mission(mission_id: int, user: dict = Depends(auth.require_roles("approver", "admin"))):
    """This endpoint marks an approved mission as executed, the final state."""
    return transition(mission_id, {"APPROVED"}, "EXECUTED", user)


@app.delete("/api/missions/{mission_id}", status_code=204, tags=["missions"])
def delete_mission(mission_id: int, user: dict = Depends(auth.require_roles("admin",))):
    with get_db() as db:
        mission = fetch_mission(db, mission_id)
        db.execute("DELETE FROM missions WHERE id = ?", (mission_id,))
        # This keeps a record of the deletion even though the mission itself is gone.
        write_audit(db, user, "DELETE", "mission", mission_id, {"callsign": mission["callsign"]})


# ---------------------------------------------------------------- audit & users
@app.get("/api/audit", tags=["audit"])
def audit_log(limit: int = 100, user: dict = Depends(auth.require_roles("approver", "admin"))):
    """This endpoint returns the most recent audit entries, capped at 500."""
    with get_db() as db:
        rows = db.execute("SELECT * FROM audit_log ORDER BY id DESC LIMIT ?", (min(limit, 500),)).fetchall()
    return [dict(r) for r in rows]


@app.get("/api/users", tags=["users"])
def list_users(user: dict = Depends(auth.require_roles("admin",))):
    """This endpoint lists all accounts without exposing password hashes; admins only."""
    with get_db() as db:
        rows = db.execute("SELECT username, display_name, role FROM users ORDER BY username").fetchall()
    return [dict(r) for r in rows]


@app.get("/api/me", tags=["auth"])
def whoami(user: dict = Depends(auth.current_user)):
    return user


# ---------------------------------------------------------------- static frontend
# This serves the CSS and JS files under /static.
app.mount("/static", StaticFiles(directory="app/static"), name="static")


@app.get("/", include_in_schema=False)
def index():
    """This serves the single-page frontend at the root URL."""
    return FileResponse("app/static/index.html")