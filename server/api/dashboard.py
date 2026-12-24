"""Server-rendered dashboard pages and bounded, single-process browser sessions."""

from dataclasses import dataclass
from pathlib import Path
from secrets import token_urlsafe
from threading import Lock
from time import monotonic

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

pages = APIRouter(include_in_schema=False)
templates = Jinja2Templates(directory=str(Path(__file__).resolve().parents[2] / "web/templates"))
NAV = {
    "board": "Overview",
    "analysis": "Dependencies",
    "forecast": "Merge forecast",
    "tasks": "Task plans",
    "history": "Activity",
}
COOKIE = "avcs_session"
TTL = 3600

# Match registered route templates, never user-controlled path prefixes.
BROWSER_ROUTES = {
    "GET": {
        "/projects", "/dashboard/overview", "/stream", "/analysis/graph",
        "/analysis/contracts", "/analysis/dependencies", "/analysis/api-consumers",
        "/analysis/contract-compatibility", "/intelligence/merge-forecasts",
        "/intelligence/coordination-risks", "/intelligence/agents/{agent_id}/reliability",
        "/orchestration/plans", "/orchestration/capabilities", "/orchestration/recovery",
        "/orchestration/risks", "/orchestration/approvals", "/orchestration/tasks/{task_id}",
        "/orchestration/tasks/{task_id}/recommend",
    },
    "POST": {
        "/projects/connect", "/projects/{project_id}/sync", "/analysis",
        "/analysis/blast-radius", "/intelligence/replay", "/intelligence/merge-forecasts",
        "/claims/{claim_id}/approve", "/orchestration/plans",
        "/orchestration/plans/{plan_id}/activate", "/orchestration/approvals/{approval_id}/decide",
    },
    "DELETE": {"/dashboard/session"},
}


@dataclass(frozen=True)
class Session:
    token_id: str
    nonce: str
    expires: float


class DashboardSessions:
    def __init__(self):
        self._sessions: dict[str, Session] = {}
        self._lock = Lock()

    def create(self, request: Request, response: Response, token_id: str) -> str:
        key = token_urlsafe(32)
        session = Session(token_id, token_urlsafe(24), monotonic() + TTL)
        with self._lock:
            self._sessions.pop(request.cookies.get(COOKIE), None)
            while len(self._sessions) >= 1024:
                self._sessions.pop(next(iter(self._sessions)))
            self._sessions[key] = session
        response.set_cookie(COOKIE, key, secure=request.url.scheme == "https",
                            httponly=True, samesite="strict")
        return session.nonce

    def lookup(self, request: Request) -> Session | None:
        key = request.cookies.get(COOKIE)
        with self._lock:
            session = self._sessions.get(key)
            if session and session.expires <= monotonic():
                self._sessions.pop(key)
                return None
            return session

    def authenticated(self, request: Request) -> Session | None:
        if request.scope["route"].path not in BROWSER_ROUTES.get(request.method, ()):
            return None
        session = self.lookup(request)
        if session and session.nonce == request.headers.get("x-dashboard-session"):
            return session
        return None

    def close(self, request: Request) -> None:
        if not self.authenticated(request):
            raise HTTPException(401, "Session expired")
        with self._lock:
            self._sessions.pop(request.cookies.get(COOKIE), None)


@pages.delete("/dashboard/session", status_code=204)
def logout(request: Request, response: Response):
    request.app.state.dashboard_sessions.close(request)
    response.delete_cookie(COOKIE)


@pages.get("/dashboard", response_class=HTMLResponse)
@pages.get("/dashboard/{page}", response_class=HTMLResponse)
def dashboard_page(request: Request, page: str = "board"):
    if request.url.path == "/dashboard":
        page = "board"
    if page not in NAV:
        raise HTTPException(404, "Page not found")
    session = request.app.state.dashboard_sessions.lookup(request)
    if session and not request.app.state.service.session_human(session.token_id):
        session = None
    return templates.TemplateResponse(
        request=request, name="dashboard.html",
        context={"page": page, "nav": NAV, "nonce": session.nonce if session else ""},
    )
