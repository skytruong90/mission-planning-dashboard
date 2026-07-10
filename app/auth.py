"""Token authentication and role-based access control.

Login exchanges credentials for an opaque bearer token. Route handlers
declare the roles allowed to call them via `require_roles(...)`; the
dependency resolves the token to a user and rejects anyone whose role
is not on the list.
"""

import secrets
from typing import Optional

from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from .database import get_db, hash_password

bearer = HTTPBearer(auto_error=False)


def login(username: str, password: str) -> dict:
    with get_db() as db:
        row = db.execute(
            "SELECT * FROM users WHERE username = ? AND password_hash = ?",
            (username, hash_password(password)),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=401, detail="Invalid username or password")
        token = secrets.token_hex(24)
        db.execute("INSERT INTO tokens (token, user_id) VALUES (?, ?)", (token, row["id"]))
        return {
            "token": token,
            "username": row["username"],
            "display_name": row["display_name"],
            "role": row["role"],
        }


def logout(token: str) -> None:
    with get_db() as db:
        db.execute("DELETE FROM tokens WHERE token = ?", (token,))


def current_user(creds: Optional[HTTPAuthorizationCredentials] = Depends(bearer)) -> dict:
    if creds is None:
        raise HTTPException(status_code=401, detail="Missing bearer token")
    with get_db() as db:
        row = db.execute(
            """SELECT u.username, u.display_name, u.role FROM tokens t
               JOIN users u ON u.id = t.user_id WHERE t.token = ?""",
            (creds.credentials,),
        ).fetchone()
    if not row:
        raise HTTPException(status_code=401, detail="Invalid or expired token")
    return {"username": row["username"], "display_name": row["display_name"], "role": row["role"]}


def require_roles(*roles: str):
    def checker(user: dict = Depends(current_user)) -> dict:
        if user["role"] not in roles:
            raise HTTPException(
                status_code=403,
                detail=f"Role '{user['role']}' is not permitted to perform this action",
            )
        return user

    return checker
