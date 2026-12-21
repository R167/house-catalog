"""Calls to the catalog, as protocol/ingest.proto describes them."""

import gzip
import json
from typing import Any

import aiohttp
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .const import ADDRESS

SERVICE = "/house.ingest.v1.IngestService/"
MAX_BYTES = 2 * 1024 * 1024
TIMEOUT = 30


class CatalogError(Exception):
    """A call that failed. The code is the catalog's, or one of ours."""

    def __init__(self, code: str, message: str, retry_after: int = 0) -> None:
        """Keep what the catalog said."""
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message
        self.retry_after = retry_after


async def call(
    hass: HomeAssistant, method: str, body: dict[str, Any], key: str | None = None
) -> dict[str, Any]:
    """Send one message and return the answer.

    The certificate is checked, which is the session's default, and a redirect is
    an error, so the key goes to ADDRESS and nowhere else.
    """
    data = json.dumps(body, allow_nan=False).encode()
    if len(data) > MAX_BYTES:
        raise CatalogError("too_large", "More is shared than fits in one message")
    headers = {
        "Content-Type": "application/json",
        "Content-Encoding": "gzip",
        "Connect-Protocol-Version": "1",
    }
    if key:
        headers["Authorization"] = f"Bearer {key}"
    try:
        async with async_get_clientsession(hass).post(
            ADDRESS + SERVICE + method,
            data=gzip.compress(data),
            headers=headers,
            allow_redirects=False,
            timeout=aiohttp.ClientTimeout(total=TIMEOUT),
        ) as response:
            try:
                answer = json.loads(await response.read())
            except ValueError:
                answer = None
            if response.status == 200 and isinstance(answer, dict):
                return answer
            if not isinstance(answer, dict) or not isinstance(answer.get("code"), str):
                # Something in between answered, not the catalog.
                raise CatalogError("unavailable", f"HTTP status {response.status}")
            after = response.headers.get("Retry-After", "")
            raise CatalogError(
                answer["code"],
                str(answer.get("message", ""))[:200],
                int(after) if after.isdecimal() else 0,
            )
    except (aiohttp.ClientError, TimeoutError) as err:
        raise CatalogError("unavailable", str(err) or "No answer") from err
