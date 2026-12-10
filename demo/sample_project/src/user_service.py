"""User lookup and business logic."""

from src.database import UserStore
from src.models import User


def find_user(store: UserStore, user_id: str) -> User | None:
    return store.get_user(user_id)
