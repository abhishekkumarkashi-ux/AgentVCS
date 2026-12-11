"""Small storage boundary used by the application services."""

from contextlib import AbstractContextManager
from typing import Any, Protocol


class DatabaseIntegrityError(Exception):
    """Backend-neutral database constraint violation raised by repository adapters."""


class Transaction(Protocol):
    def execute(self, sql: str, parameters: tuple[Any, ...] = ()) -> Any: ...

    def executemany(self, sql: str, parameters: Any) -> Any: ...


class Repository(Protocol):
    def transaction(self, *, immediate: bool = False) -> AbstractContextManager[Transaction]: ...

    def read(self) -> AbstractContextManager[Transaction]: ...
