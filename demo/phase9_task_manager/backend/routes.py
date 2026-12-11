"""REST API routes for authentication and task management."""

from __future__ import annotations

import sqlite3

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.security import HTTPAuthorizationCredentials

from . import repository
from .auth import bearer_scheme, create_session, get_current_user, get_db_path_from_request, revoke_session
from .database import session_connection
from .schemas import (
    AuthTokenResponse,
    TaskCreate,
    TaskListResponse,
    TaskResponse,
    TaskStatus,
    TaskUpdate,
    UserLogin,
    UserRegister,
    UserResponse,
)

router = APIRouter(prefix="/api", tags=["task-manager"])


@router.get("/health")
def health(request: Request) -> dict[str, str]:
    with session_connection(get_db_path_from_request(request)) as conn:
        conn.execute("SELECT 1").fetchone()
    return {"status": "ok", "service": "phase9-task-manager"}


@router.post("/auth/register", response_model=AuthTokenResponse, status_code=status.HTTP_201_CREATED)
def register(payload: UserRegister, request: Request) -> AuthTokenResponse:
    with session_connection(get_db_path_from_request(request)) as conn:
        try:
            user = repository.create_user(conn, payload.username, payload.password, payload.display_name)
        except sqlite3.IntegrityError as exc:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Username is already registered.",
            ) from exc
        token, expires_at = create_session(conn, user.id)
    return AuthTokenResponse(token=token, expires_at=expires_at, user=user)


@router.post("/auth/login", response_model=AuthTokenResponse)
def login(payload: UserLogin, request: Request) -> AuthTokenResponse:
    with session_connection(get_db_path_from_request(request)) as conn:
        user = repository.verify_user_credentials(conn, payload.username, payload.password)
        if user is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid username or password.",
            )
        token, expires_at = create_session(conn, user.id)
    return AuthTokenResponse(token=token, expires_at=expires_at, user=user)


@router.get("/auth/me", response_model=UserResponse)
def me(current_user: UserResponse = Depends(get_current_user)) -> UserResponse:
    return current_user


@router.post("/auth/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
) -> None:
    if credentials is not None and credentials.credentials:
        with session_connection(get_db_path_from_request(request)) as conn:
            revoke_session(conn, credentials.credentials)


@router.get("/tasks", response_model=TaskListResponse)
def list_tasks(
    request: Request,
    status_filter: TaskStatus | None = Query(default=None, alias="status"),
    current_user: UserResponse = Depends(get_current_user),
) -> TaskListResponse:
    _ = current_user
    with session_connection(get_db_path_from_request(request)) as conn:
        items = repository.list_tasks(conn, status_filter=status_filter)
    return TaskListResponse(tasks=items, total=len(items))


@router.post("/tasks", response_model=TaskResponse, status_code=status.HTTP_201_CREATED)
def create_task(
    payload: TaskCreate,
    request: Request,
    current_user: UserResponse = Depends(get_current_user),
) -> TaskResponse:
    if not payload.title.strip():
        raise HTTPException(status_code=422, detail="Task title cannot be empty.")
    with session_connection(get_db_path_from_request(request)) as conn:
        return repository.create_task(conn, current_user.id, payload)


@router.get("/tasks/{task_id}", response_model=TaskResponse)
def get_task(
    task_id: int,
    request: Request,
    current_user: UserResponse = Depends(get_current_user),
) -> TaskResponse:
    _ = current_user
    with session_connection(get_db_path_from_request(request)) as conn:
        task = repository.get_task(conn, task_id)
    if task is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Task not found.")
    return task


@router.patch("/tasks/{task_id}", response_model=TaskResponse)
def update_task(
    task_id: int,
    payload: TaskUpdate,
    request: Request,
    current_user: UserResponse = Depends(get_current_user),
) -> TaskResponse:
    _ = current_user
    with session_connection(get_db_path_from_request(request)) as conn:
        try:
            updated = repository.update_task(conn, task_id, payload)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    if updated is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Task not found.")
    return updated


@router.delete("/tasks/{task_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_task(
    task_id: int,
    request: Request,
    current_user: UserResponse = Depends(get_current_user),
) -> None:
    _ = current_user
    with session_connection(get_db_path_from_request(request)) as conn:
        deleted = repository.delete_task(conn, task_id)
    if not deleted:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Task not found.")
