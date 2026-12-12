"""Authenticated REST client shared by AgentVCS command-line workflows."""

import os
from typing import Any

import httpx


class LedgerClientError(Exception):
    """Raised when the ledger API rejects a request or cannot be reached."""


class LedgerUnavailableError(LedgerClientError):
    """Raised when the ledger cannot be reached or returns a server error."""


class LedgerClient:
    def __init__(
        self,
        base_url: str | None = None,
        token: str | None = None,
        *,
        transport: httpx.BaseTransport | None = None,
        client_tag: str = "cli",
        timeout: float | None = None,
    ) -> None:
        self.base_url = (base_url or os.environ.get("AGENTVCS_SERVER_URL", "http://127.0.0.1:8000")).rstrip("/")
        self.token = token or os.environ.get("AGENTVCS_TOKEN")
        if not self.token:
            raise LedgerClientError("set AGENTVCS_TOKEN to the bearer token issued during avcs init")
        resolved_timeout = (
            timeout
            if timeout is not None
            else float(os.environ.get("AGENTVCS_HTTP_TIMEOUT", "30.0"))
        )
        self._client = httpx.Client(
            base_url=self.base_url,
            headers={
                "Authorization": f"Bearer {self.token}",
                "X-AgentVCS-Client": client_tag,
            },
            timeout=httpx.Timeout(max(1.0, resolved_timeout), connect=5.0),
            transport=transport,
        )

    def __enter__(self) -> "LedgerClient":
        return self

    def __exit__(self, _exc_type, _exc, _traceback) -> None:
        self.close()

    def close(self) -> None:
        self._client.close()

    def request(self, method: str, path: str, **kwargs: Any) -> Any:
        try:
            response = self._client.request(method, path, **kwargs)
        except httpx.TransportError as error:
            raise LedgerUnavailableError(
                f"could not reach AgentVCS at {self.base_url}: {error}"
            ) from error
        except httpx.HTTPError as error:
            raise LedgerClientError(
                f"AgentVCS request failed at {self.base_url}: {error}"
            ) from error
        if response.is_error:
            try:
                body = response.json()
            except ValueError:
                body = response.text
            if (
                response.status_code == 409
                and path == "/claims"
                and isinstance(body, dict)
                and body.get("status") == "contested"
            ):
                return body
            detail = body.get("detail", body) if isinstance(body, dict) else body
            if response.status_code >= 500:
                raise LedgerUnavailableError(
                    f"AgentVCS returned HTTP {response.status_code}: {detail}"
                )
            raise LedgerClientError(f"AgentVCS returned HTTP {response.status_code}: {detail}")
        if response.status_code == 204:
            return None
        try:
            return response.json()
        except ValueError as error:
            raise LedgerClientError("AgentVCS returned an invalid JSON response") from error
