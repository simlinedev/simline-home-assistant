"""Small async client for the parts of the Simline REST API this integration uses.

Endpoints (see https://api.simline.dev/v1/openapi.json):

- ``POST /v1/messages``: send a text (scope ``send``).
- ``GET /v1/messages?limit=1``: used to check the ``read`` scope.
- ``GET/POST /v1/webhooks``, ``DELETE /v1/webhooks/{id}``: webhook endpoints (scopes
  ``read`` and ``send``).

Errors come back as ``{"error": "<code>", "message": "<sentence>"}``.
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import hmac
import time
from typing import Any

import aiohttp

REQUEST_TIMEOUT = aiohttp.ClientTimeout(total=20)


class SimlineError(Exception):
    """Base error."""


class SimlineConnectionError(SimlineError):
    """The API could not be reached."""


class SimlineApiError(SimlineError):
    """The API answered with an error."""

    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(f"{status} {code}: {message}")
        self.status = status
        self.code = code
        self.message = message


class SimlineAuthError(SimlineApiError):
    """401: the API key is missing, unknown or revoked."""


class SimlineForbiddenError(SimlineApiError):
    """403: e.g. the key lacks a scope, or the workspace is suspended."""


@dataclass(frozen=True, slots=True)
class KeyAccess:
    """What an API key may do."""

    send: bool
    read: bool

    @property
    def webhooks(self) -> bool:
        """Webhook endpoints need both scopes."""
        return self.send and self.read


class SimlineClient:
    """Async client bound to one API key."""

    def __init__(
        self, session: aiohttp.ClientSession, api_key: str, base_url: str
    ) -> None:
        self._session = session
        self._api_key = api_key
        self._base_url = base_url.rstrip("/")

    @property
    def base_url(self) -> str:
        """The API base URL."""
        return self._base_url

    async def _request(
        self,
        method: str,
        path: str,
        *,
        json: dict[str, Any] | None = None,
        params: dict[str, str] | None = None,
    ) -> Any:
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Accept": "application/json",
            "User-Agent": "simline-home-assistant",
        }
        try:
            async with self._session.request(
                method,
                f"{self._base_url}{path}",
                json=json,
                params=params,
                headers=headers,
                timeout=REQUEST_TIMEOUT,
            ) as response:
                if response.status == 204:
                    return None
                try:
                    body = await response.json(content_type=None)
                except ValueError:
                    body = None
                if response.status >= 400:
                    code = "http_error"
                    message = f"HTTP {response.status}"
                    if isinstance(body, dict):
                        code = str(body.get("error", code))
                        message = str(body.get("message", message))
                    if response.status == 401:
                        raise SimlineAuthError(response.status, code, message)
                    if response.status == 403:
                        raise SimlineForbiddenError(response.status, code, message)
                    raise SimlineApiError(response.status, code, message)
                return body
        except (aiohttp.ClientError, TimeoutError) as err:
            raise SimlineConnectionError(str(err) or type(err).__name__) from err

    async def check_access(self) -> KeyAccess:
        """Work out the key's scopes without sending anything.

        ``GET /v1/webhooks`` needs ``read`` and ``send``; ``GET /v1/messages`` needs ``read``.
        A key with neither scope still authenticates, so 401 means an invalid key.
        """
        try:
            await self._request("GET", "/v1/webhooks")
        except SimlineForbiddenError:
            pass
        else:
            return KeyAccess(send=True, read=True)
        try:
            await self._request("GET", "/v1/messages", params={"limit": "1"})
        except SimlineForbiddenError:
            # No read scope; every key has at least one scope, so it is send-only.
            return KeyAccess(send=True, read=False)
        return KeyAccess(send=False, read=True)

    async def send_message(
        self,
        to: str,
        body: str,
        *,
        sender: str | None = None,
        channel: str | None = None,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        """``POST /v1/messages``. Returns the stored message (status ``queued``/``dispatched``…)."""
        payload: dict[str, Any] = {"to": to, "body": body}
        if sender:
            payload["from"] = sender
        if channel:
            payload["channel"] = channel
        if idempotency_key:
            payload["idempotencyKey"] = idempotency_key
        result: dict[str, Any] = await self._request(
            "POST", "/v1/messages", json=payload
        )
        return result

    async def create_webhook(
        self, url: str, events: list[str], description: str
    ) -> dict[str, Any]:
        """``POST /v1/webhooks``. The response carries ``id`` and ``secret`` (shown once)."""
        result: dict[str, Any] = await self._request(
            "POST",
            "/v1/webhooks",
            json={"url": url, "events": events, "description": description},
        )
        return result

    async def delete_webhook(self, webhook_id: str) -> None:
        """``DELETE /v1/webhooks/{id}``."""
        await self._request("DELETE", f"/v1/webhooks/{webhook_id}")


def verify_signature(
    secret: str,
    header: str | None,
    body: bytes,
    *,
    now: float | None = None,
    tolerance: int = 300,
) -> bool:
    """Check ``Simline-Signature: t=<unix seconds>,v1=<hex HMAC-SHA256(secret, t + "." + body)>``.

    The key is the whole secret string (``whsec_…`` included). During a secret rotation the
    header carries several ``v1=`` values; any match is accepted. Timestamps more than
    ``tolerance`` seconds away from ``now`` are rejected (replay protection).
    """
    if not header or not secret:
        return False
    timestamp: int | None = None
    macs: list[str] = []
    for part in header.split(","):
        key, _, value = part.partition("=")
        key, value = key.strip(), value.strip()
        if key == "t" and value.isdigit():
            timestamp = int(value)
        elif key == "v1":
            macs.append(value)
    if timestamp is None or not macs:
        return False
    current = time.time() if now is None else now
    if abs(current - timestamp) > tolerance:
        return False
    expected = hmac.new(
        secret.encode(), f"{timestamp}.".encode() + body, hashlib.sha256
    ).hexdigest()
    return any(hmac.compare_digest(mac, expected) for mac in macs)


def sign(secret: str, body: bytes, timestamp: int) -> str:
    """Build a ``Simline-Signature`` header (used by the tests and for manual checks)."""
    mac = hmac.new(
        secret.encode(), f"{timestamp}.".encode() + body, hashlib.sha256
    ).hexdigest()
    return f"t={timestamp},v1={mac}"
