"""HTTP routes for the sample user service."""

from fastapi import FastAPI, Header, HTTPException

from src.auth import get_current_user
from src.database import UserStore
from src.user_service import find_user


def create_app() -> FastAPI:
    app = FastAPI(title="AgentVCS demo user service")
    store = UserStore()

    @app.get("/users/{user_id}")
    def get_user(user_id: str, authorization: str = Header(default="")):
        token = authorization.removeprefix("Bearer ").strip()
        if get_current_user(token) is None:
            raise HTTPException(status_code=401, detail="Invalid bearer token")
        user = find_user(store, user_id)
        if user is None:
            raise HTTPException(status_code=404, detail="User not found")
        return {"id": user.id, "name": user.name}

    return app


app = create_app()
