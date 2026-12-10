"""Token authentication for the sample API."""

from src.models import User


def get_current_user(token: str) -> User | None:
    if token != "demo-token":
        return None
    return User(id="u-1", name="Demo User")
