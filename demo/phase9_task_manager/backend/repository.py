"""SQLite repository queries for users and tasks."""

from __future__ import annotations

import sqlite3

from .auth import hash_password, utc_now_iso, verify_password
from .schemas import TaskCreate, TaskResponse, TaskStatus, TaskUpdate, UserResponse


def create_user(conn: sqlite3.Connection, username: str, password: str, display_name: str = "") -> UserResponse:
    clean_display = display_name.strip() or username
    now = utc_now_iso()
    cursor = conn.execute(
        """
        INSERT INTO users (username, password_hash, display_name, created_at)
        VALUES (?, ?, ?, ?)
        """,
        (username, hash_password(password), clean_display, now),
    )
    conn.commit()
    return UserResponse(
        id=int(cursor.lastrowid),
        username=username,
        display_name=clean_display,
        created_at=now,
    )


def verify_user_credentials(conn: sqlite3.Connection, username: str, password: str) -> UserResponse | None:
    row = conn.execute(
        "SELECT id, username, password_hash, display_name, created_at FROM users WHERE username = ?",
        (username,),
    ).fetchone()
    if row is None or not verify_password(password, str(row["password_hash"])):
        return None
    return UserResponse(
        id=int(row["id"]),
        username=str(row["username"]),
        display_name=str(row["display_name"]),
        created_at=str(row["created_at"]),
    )


def _row_to_task(row: sqlite3.Row) -> TaskResponse:
    return TaskResponse(
        id=int(row["id"]),
        title=str(row["title"]),
        description=str(row["description"]),
        status=row["status"],
        owner_id=int(row["owner_id"]),
        owner_username=str(row["owner_username"]),
        created_at=str(row["created_at"]),
        updated_at=str(row["updated_at"]),
    )


def list_tasks(conn: sqlite3.Connection, status_filter: TaskStatus | None = None) -> list[TaskResponse]:
    sql = """
        SELECT t.id, t.title, t.description, t.status, t.owner_id, u.username AS owner_username,
               t.created_at, t.updated_at
        FROM tasks t
        JOIN users u ON u.id = t.owner_id
    """
    params: list[object] = []
    if status_filter is not None:
        sql += " WHERE t.status = ?"
        params.append(status_filter)
    sql += " ORDER BY t.id DESC"
    rows = conn.execute(sql, tuple(params)).fetchall()
    return [_row_to_task(row) for row in rows]


def get_task(conn: sqlite3.Connection, task_id: int) -> TaskResponse | None:
    row = conn.execute(
        """
        SELECT t.id, t.title, t.description, t.status, t.owner_id, u.username AS owner_username,
               t.created_at, t.updated_at
        FROM tasks t
        JOIN users u ON u.id = t.owner_id
        WHERE t.id = ?
        """,
        (task_id,),
    ).fetchone()
    return _row_to_task(row) if row is not None else None


def create_task(conn: sqlite3.Connection, owner_id: int, payload: TaskCreate) -> TaskResponse:
    now = utc_now_iso()
    cursor = conn.execute(
        """
        INSERT INTO tasks (title, description, status, owner_id, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (payload.title.strip(), payload.description.strip(), payload.status, owner_id, now, now),
    )
    conn.commit()
    created = get_task(conn, int(cursor.lastrowid))
    assert created is not None
    return created


def update_task(conn: sqlite3.Connection, task_id: int, payload: TaskUpdate) -> TaskResponse | None:
    existing = get_task(conn, task_id)
    if existing is None:
        return None
    title = payload.title.strip() if payload.title is not None else existing.title
    description = payload.description.strip() if payload.description is not None else existing.description
    new_status = payload.status if payload.status is not None else existing.status
    if not title:
        raise ValueError("Task title cannot be empty.")
    now = utc_now_iso()
    conn.execute(
        "UPDATE tasks SET title = ?, description = ?, status = ?, updated_at = ? WHERE id = ?",
        (title, description, new_status, now, task_id),
    )
    conn.commit()
    return get_task(conn, task_id)


def delete_task(conn: sqlite3.Connection, task_id: int) -> bool:
    cursor = conn.execute("DELETE FROM tasks WHERE id = ?", (task_id,))
    conn.commit()
    return cursor.rowcount > 0
