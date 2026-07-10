"""Token authentication and role-based access control."""

import secrets
from typing import Optional

from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from .database import get_db, hash_password

# This extracts the bearer token from the Authorization header on each request.
bearer = HTTPBearer(auto_error=False)


def login(username: str, password: str) -> dict:
    """This method checks the user's credentials."""
    with get_db() as db:
        # This looks up the user by username and hashed password in one query.
        row = db.execute(
            "SELECT * FROM users WHERE username = ? AND password_hash = ?",
            (username, hash_password(password)),
        ).fetchone()
        # This rejects the login if no matching user was found.
        if not row:
            raise HTTPException(status_code=401, detail="Invalid username or password")
        token = secrets.token_hex(24)
        db.execute("INSERT INTO tokens (token, user_id) VALUES (?, ?)", (token, row["id"]))
        # This returns the token plus basic user info for the frontend to display.
        return {
            "token": token,
            "username": row["username"],
            "display_name": row["display_name"],
            "role": row["role"],
        }


def logout(token: str) -> None:
    """This method deletes the token so it can no longer be used."""
    with get_db() as db:
        db.execute("DELETE FROM tokens WHERE token = ?", (token,))


def current_user(creds: Optional[HTTPAuthorizationCredentials] = Depends(bearer)) -> dict:
    """This method resolves the bearer token into the logged-in user."""
    # This blocks the request if no Authorization header was sent.
    if creds is None:
        raise HTTPException(status_code=401, detail="Missing bearer token")
    # This joins the tokens table to users to find who owns this token.
    with get_db() as db:
        row = db.execute(
            """SELECT u.username, u.display_name, u.role FROM tokens t
               JOIN users u ON u.id = t.user_id WHERE t.token = ?""",
            (creds.credentials,),
        ).fetchone()
    # This blocks the request if the token is unknown or was deleted.
    if not row:
        raise HTTPException(status_code=401, detail="Invalid or expired token")
    return {"username": row["username"], "display_name": row["display_name"], "role": row["role"]}


def require_roles(*roles: str):
    """This method builds a dependency that only allows the listed roles through."""
    def checker(user: dict = Depends(current_user)) -> dict:
        # This returns 403 when the user's role is not on the allowed list.
        if user["role"] not in roles:
            raise HTTPException(
                status_code=403,
                detail=f"Role '{user['role']}' is not permitted to perform this action",
            )
        return user

    return checker