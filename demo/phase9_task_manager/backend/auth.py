"""Authentication and session helpers for the Team Task Manager backend."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import hmac
from pathlib import Path
import secrets
import sqlite3

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from .config import DEFAULT_SESSION_TTL_HOURS
from .database import session_connection
from .schemas import UserResponse

bearer_scheme = HTTPBearer(auto_error=False)
PBKDF2_ITERATIONS = 100_000


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def utc_now_iso() -> str:
    return utc_now().isoformat()


def hash_password(password: str, salt: bytes | None = None) -> str:
    """Hash a password with PBKDF2-HMAC-SHA256 and a random salt."""
    salt_bytes = salt or secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt_bytes, PBKDF2_ITERATIONS)
    return f"pbkdf2_sha256${PBKDF2_ITERATIONS}${salt_bytes.hex()}${digest.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    """Verify a plaintext password against a stored PBKDF2 digest."""
    try:
        algorithm, iterations_raw, salt_hex, digest_hex = stored_hash.split("$", 3)
        if algorithm != "pbkdf2_sha256":
            return False
        iterations = int(iterations_raw)
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(digest_hex)
    except (ValueError, TypeError):
        return False
    actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    return hmac.compare_digest(actual, expected)


def hash_session_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def create_session(conn: sqlite3.Connection, user_id: int) -> tuple[str, str]:
    """Create a session token for user_id and persist only its SHA-256 hash."""
    plaintext = f"tm_{secrets.token_urlsafe(32)}"
    token_hash = hash_session_token(plaintext)
    now = utc_now()
    expires_at = (now + timedelta(hours=DEFAULT_SESSION_TTL_HOURS)).isoformat()
    conn.execute(
        "INSERT INTO sessions (token_hash, user_id, created_at, expires_at) VALUES (?, ?, ?, ?)",
        (token_hash, user_id, now.isoformat(), expires_at),
    )
    conn.commit()
    return plaintext, expires_at


def revoke_session(conn: sqlite3.Connection, token: str) -> None:
    conn.execute("DELETE FROM sessions WHERE token_hash = ?", (hash_session_token(token),))
    conn.commit()


def authenticate_token(conn: sqlite3.Connection, token: str) -> UserResponse | None:
    """Return the authenticated user if the session token exists and has not expired."""
    row = conn.execute(
        """
        SELECT u.id, u.username, u.display_name, u.created_at, s.expires_at
        FROM sessions s
        JOIN users u ON u.id = s.user_id
        WHERE s.token_hash = ?
        """,
        (hash_session_token(token),),
    ).fetchone()
    if row is None:
        return None
    if datetime.fromisoformat(row["expires_at"]) <= utc_now():
        conn.execute("DELETE FROM sessions WHERE token_hash = ?", (hash_session_token(token),))
        conn.commit()
        return None
    return UserResponse(
        id=int(row["id"]),
        username=str(row["username"]),
        display_name=str(row["display_name"]),
        created_at=str(row["created_at"]),
    )


def get_db_path_from_request(request: Request) -> Path | None:
    return getattr(request.app.state, "db_path", None)


def get_current_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
) -> UserResponse:
    """Resolve the current authenticated user from the Bearer header."""
    if credentials is None or not credentials.credentials:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentication required.")
    with session_connection(get_db_path_from_request(request)) as conn:
        user = authenticate_token(conn, credentials.credentials)
    if user is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or expired session token.")
    return user
