"""Calls and the connection to the catalog, as protocol/ingest.proto has them."""

import asyncio
from collections.abc import Callable
import gzip
import json
from typing import Any

import aiohttp
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import (
    async_create_clientsession,
    async_get_clientsession,
)

from .const import ADDRESS

SERVICE = "/house.ingest.v1.IngestService/"
MAX_BYTES = 2 * 1024 * 1024
TIMEOUT = 30
OPEN_TIMEOUT = 10
SUBPROTOCOL = "house.ingest.v1"
# How often the catalog has to show that it is there.
HEARTBEAT = 30
# What the catalog closes a connection with. Any other code is "unavailable".
CLOSED = {
    1012: "restart",
    4400: "invalid_argument",
    4401: "unauthenticated",
    4403: "paused",
    4409: "aborted",
    4429: "resource_exhausted",
}


class CatalogError(Exception):
    """A call that failed. The code is the catalog's, or one of ours."""

    def __init__(self, code: str, message: str, retry_after: int = 0) -> None:
        """Keep what the catalog said."""
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message
        self.retry_after = retry_after


def _message(body: dict[str, Any]) -> bytes:
    data = json.dumps(body, allow_nan=False).encode()
    if len(data) > MAX_BYTES:
        raise CatalogError("too_large", "More is shared than fits in one message")
    return data


async def call(
    hass: HomeAssistant, method: str, body: dict[str, Any], key: str | None = None
) -> dict[str, Any]:
    """Send one message and return the answer.

    The certificate is checked, which is the session's default, and a redirect is
    an error, so the key goes to ADDRESS and nowhere else.
    """
    data = _message(body)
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


async def _no_redirect(
    request: aiohttp.ClientRequest, handler: aiohttp.ClientHandlerType
) -> aiohttp.ClientResponse:
    """Refuse a redirect: opening a WebSocket would follow it with the key."""
    response = await handler(request)
    if 300 <= response.status < 400:
        response.close()
        raise aiohttp.ClientError(f"HTTP status {response.status}")
    return response


type Line = aiohttp.ClientWebSocketResponse


class Connection:
    """A WebSocket to the catalog, over which reports go and answers come.

    The catalog can also say that something changed there, and pass on a command. It
    can say nothing else: any other message is dropped.
    """

    def __init__(
        self,
        hass: HomeAssistant,
        changed: Callable[[dict[str, Any]], None],
        commanded: Callable[[dict[str, Any], Line], None],
        ended: Callable[[], None],
    ) -> None:
        """Have the first two called for such a message, and ended when it breaks."""
        self._hass = hass
        self._changed = changed
        self._commanded = commanded
        self._ended = ended
        self._session = async_create_clientsession(hass, middlewares=(_no_redirect,))
        self._socket: aiohttp.ClientWebSocketResponse | None = None
        self._reader: asyncio.Task[None] | None = None
        self._answer: asyncio.Future[dict[str, Any]] | None = None
        # Why it ended by itself.
        self.error: CatalogError | None = None

    @property
    def is_open(self) -> bool:
        """Return whether a report can go over it."""
        return self._socket is not None and self.error is None

    async def open(self, key: str) -> None:
        """Connect. The certificate is checked, as in call()."""
        self.error = None
        try:
            async with asyncio.timeout(OPEN_TIMEOUT):
                socket = await self._session.ws_connect(
                    ADDRESS + SERVICE + "Connect",
                    headers={"Authorization": f"Bearer {key}"},
                    protocols=(SUBPROTOCOL,),
                    heartbeat=HEARTBEAT,
                    max_msg_size=MAX_BYTES,
                    timeout=aiohttp.ClientWSTimeout(ws_close=2),
                )
        except (aiohttp.ClientError, TimeoutError) as err:
            raise CatalogError("unavailable", str(err) or "No answer") from err
        self._socket = socket
        if socket.protocol != SUBPROTOCOL:
            await self.close()
            raise CatalogError("unavailable", "Not the catalog's WebSocket")
        self._reader = self._hass.async_create_background_task(
            self._read(socket), "house_catalog connection"
        )

    async def close(self) -> None:
        """Close it, if it is open, and forget why it ended."""
        self.error = None
        if self._reader:
            self._reader.cancel()
            self._reader = None
        if self._socket:
            socket, self._socket = self._socket, None
            await socket.close()

    async def report(self, body: dict[str, Any]) -> dict[str, Any]:
        """Send a report and return the answer."""
        data = _message({"report": body}).decode()
        if self.error:
            raise self.error
        if not self._socket:
            raise CatalogError("unavailable", "Not connected")
        self._answer = asyncio.get_running_loop().create_future()
        try:
            async with asyncio.timeout(TIMEOUT):
                await self._socket.send_str(data)
                return await self._answer
        except (aiohttp.ClientError, ConnectionError, TimeoutError) as err:
            self.error = self.error or CatalogError(
                "unavailable", str(err) or "No answer"
            )
            raise self.error from err
        finally:
            self._answer = None

    def holds(self, line: Line) -> bool:
        """Return whether the connection that a command came over is still open."""
        return self.is_open and self._socket is line

    async def result(self, line: Line, body: dict[str, Any]) -> None:
        """Send the result of a command over the connection it came by, or not at all."""
        if not self.holds(line):
            return
        try:
            async with asyncio.timeout(TIMEOUT):
                await line.send_str(_message({"result": body}).decode())
        except aiohttp.ClientError, ConnectionError, TimeoutError:
            pass  # the reader or the next report finds out what is wrong

    def _is_waiting(self) -> bool:
        return self._answer is not None and not self._answer.done()

    async def _read(self, socket: aiohttp.ClientWebSocketResponse) -> None:
        """Take what comes, until the connection ends."""
        error = CatalogError("unavailable", "The connection broke")
        try:
            while True:
                message = await socket.receive()
                if message.type is aiohttp.WSMsgType.CLOSE:
                    code = CLOSED.get(message.data, "unavailable")
                    error = CatalogError(code, str(message.extra or code)[:200])
                if message.type is not aiohttp.WSMsgType.TEXT:
                    return
                try:
                    said = json.loads(message.data)
                except ValueError:
                    error = CatalogError("unavailable", "Not a message of the catalog")
                    return
                if not isinstance(said, dict):
                    continue
                if isinstance(changed := said.get("changed"), dict):
                    self._changed(changed)
                if isinstance(command := said.get("command"), dict):
                    self._commanded(command, socket)
                answer = said.get("report")
                if isinstance(answer, dict) and self._is_waiting():
                    self._answer.set_result(answer)
        finally:
            # Not when close() cancelled it.
            if self._socket is socket:
                self.error = self.error or error
                if self._is_waiting():
                    self._answer.set_exception(self.error)
                self._ended()
