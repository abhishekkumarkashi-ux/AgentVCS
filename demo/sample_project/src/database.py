"""In-memory data access used by the self-contained demo."""

from src.models import User


class UserStore:
    def __init__(self) -> None:
        self._users = {"u-1": User(id="u-1", name="Demo User")}

    def get_user(self, user_id: str) -> User | None:
        return self._users.get(user_id)
