"""Sends to the catalog what changed, and has the commands run that come back.

It keeps a connection open and sends nothing over it while nothing changes. Where there
can be none it sends each Report as a request of its own, and one each minute.
"""

import asyncio
from collections.abc import Coroutine
from datetime import datetime, timedelta
import logging
import random
import secrets
from time import monotonic
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, Event, HomeAssistant, callback
from homeassistant.helpers import (
    area_registry as ar,
    device_registry as dr,
    entity_registry as er,
    floor_registry as fr,
    issue_registry as ir,
)
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.util import dt as dt_util

from . import control
from .api import CatalogError, Connection, Line, call
from .const import (
    CONF_ASSISTANTS,
    CONF_CONTROL,
    CONF_KEY,
    CONF_ROOMS,
    CONF_SOURCE,
    DOMAIN,
)
from .shared import MEASURED, Shared, shared, timestamp, value

_LOGGER = logging.getLogger(__name__)

HOUR = 3600
FIRST_RETRY = 5
LAST_RETRY = 300
# Seconds from the first change to its Report, which takes along what follows, and
# from one Report to the next. The catalog takes one a second for long.
GATHER, APART = 1, 3
# How long it may fail before a person is told.
QUIET = 180
# A measurement that stays the same is sent again when it is this much newer.
CONFIRM = timedelta(minutes=30)
# Seconds to wait at most after the catalog closed the connection for its own reasons,
# such as a restart. Random, as all houses connect again then.
RETURN = 3
# A connection that ends sooner than this is a short one. After so many in a row, or
# when none can be opened, reports go by themselves, and a connection is tried again
# after this long.
STEADY = 300
SHORT_ONES = 3
WITHOUT = (600, 1200)
# Seconds that the result of a command waits at most for the Report before it. The
# catalog waits 10 for both, and the device can take 5 of them.
STATE_FIRST = 4
MAX_DEVICES, MAX_PLACES, MAX_VALUES = 2000, 500, 5000

type HouseCatalogEntry = ConfigEntry[Sender]


class Sender:
    """One task that sends a Report when one is due, so never two at once."""

    def __init__(
        self, hass: HomeAssistant, entry: HouseCatalogEntry, version: str
    ) -> None:
        """Begin with nothing sent."""
        self.hass = hass
        self.entry = entry
        self._version = version
        # For diagnostics.
        self.paused = False
        self.last_sent: datetime | None = None
        self.last_error: str | None = None
        self.shared = Shared()
        self.connected: set[str] = set()
        self.connection = Connection(
            hass, self._on_answer, self._on_command, self._on_ended
        )
        self.no_connection: str | None = None  # why there is none
        self._opened = self._next_open = 0.0
        self._short = 0
        self._key = ""
        # What the catalog has: the list that it named, and each entity's value.
        self._revision = ""
        self._sent: dict[str, dict[str, Any]] = {}
        self._new_run()
        # When the next Report is due. While _waiting, after an error, nothing
        # moves that forward.
        self._interval = 60
        self._next_full = 0.0
        self._due = self._last = 0.0
        self._wake = asyncio.Event()
        # While a Report is under way, and what is set when it has ended.
        self._reporting = False
        self._reported = asyncio.Event()
        self._waiting = False
        self._failures = 0
        self._failing_since: float | None = None
        self._registry_changed = False
        self._unwatch: CALLBACK_TYPE | None = None

    def _new_run(self) -> None:
        """Have the next Report say everything, whatever the catalog has."""
        self._run = secrets.token_hex(16)
        self._number = 0
        # The IDs of its commands. A command is for one run, so no longer.
        self._commands: set[str] = set()
        self._all_devices = self._all_values = True

    @callback
    def start(self, _: HomeAssistant) -> None:
        """Start, once Home Assistant has its entities."""
        for event in (
            er.EVENT_ENTITY_REGISTRY_UPDATED,
            dr.EVENT_DEVICE_REGISTRY_UPDATED,
            ar.EVENT_AREA_REGISTRY_UPDATED,
            fr.EVENT_FLOOR_REGISTRY_UPDATED,
        ):
            self.entry.async_on_unload(
                self.hass.bus.async_listen(event, self._on_registry)
            )
        self.entry.async_on_unload(self._stop_watching)
        # Unloading the entry cancels the task.
        self.entry.async_create_background_task(self.hass, self._send(), DOMAIN)

    @callback
    def _on_registry(self, _: Event) -> None:
        """Look at the devices again soon: such changes come many at a time."""
        self._registry_changed = True
        self._soon(10)

    @callback
    def _on_change(self, event: Event) -> None:
        """Send now, if it says something else than it did."""
        if self._has_news(event.data["entity_id"]):
            self._soon(max(GATHER, self._last + APART - monotonic()))

    @callback
    def _on_answer(self, answer: dict[str, Any]) -> None:
        """Take what the catalog says without being asked."""
        self._answered(answer)

    @callback
    def _on_command(self, signed: dict[str, Any], line: Line) -> None:
        """Have a command run, beside the reports and other commands."""
        try:
            command = control.check(
                signed,
                self.entry.data[CONF_SOURCE],
                self._run,
                dt_util.utcnow(),
                self._commands,
            )
        except control.Refusal as err:
            _LOGGER.warning("Refused a command: %s", err)
            if command_id := control.unchecked_id(signed):
                self._in_background(
                    self._result(line, command_id, err.outcome, err.detail)
                )
            return
        self._commands.add(command.id)
        self._in_background(self._run_command(command, line))

    def _in_background(self, what: Coroutine[Any, Any, None]) -> None:
        # Unloading the entry cancels it.
        self.entry.async_create_background_task(self.hass, what, f"{DOMAIN} command")

    async def _run_command(self, command: control.Command, line: Line) -> None:
        """Run one, and send the new state and then the result."""
        try:
            # As it is now: a room or a device may just have been taken away.
            entity_id = control.allowed(
                command, self._look(), self.entry.options.get(CONF_ASSISTANTS, False)
            )
            outcome, detail = await control.perform(self.hass, entity_id, command)
        except control.Refusal as err:
            _LOGGER.warning("Did not run a command: %s", err)
            outcome, detail = err.outcome, err.detail
        except Exception:
            _LOGGER.exception("Could not run a command")
            outcome, detail = control.FAILED, "See the log of Home Assistant"
        else:
            await self._state_first(entity_id, line)
        await self._result(line, command.id, outcome, detail)

    async def _state_first(self, entity_id: str, line: Line) -> None:
        """Wait until the catalog has what the entity shows now."""
        try:
            async with asyncio.timeout(STATE_FIRST):
                while self.connection.holds(line) and not self.paused:
                    if not self._reporting:
                        if not self._has_news(entity_id):
                            return
                        self._soon(0)
                    await self._reported.wait()
        except TimeoutError:
            pass

    async def _result(
        self, line: Line, command_id: str, outcome: str, why: str
    ) -> None:
        body = {"id": command_id, "outcome": outcome}
        if why:
            body["detail"] = why[:200]
        await self.connection.result(line, body)

    def _look(self) -> Shared:
        """Return what is shared, and what of it the catalog can operate."""
        options = self.entry.options
        return shared(
            self.hass,
            options[CONF_ROOMS],
            options.get(CONF_CONTROL, []),
            options.get(CONF_ASSISTANTS, False),
        )

    def _has_news(self, entity_id: str) -> bool:
        """Return whether the catalog wants an entity's value and has an older one."""
        if not self.shared.ids.get(entity_id, set()) & self.connected:
            return False
        state = self.hass.states.get(entity_id)
        now = value(entity_id, self.shared.kinds[entity_id], state)
        return _is_news(self._sent.get(entity_id), now)

    @callback
    def _on_ended(self) -> None:
        self._wake.set()

    def _soon(self, seconds: float) -> None:
        if not self._waiting and not self.paused:
            self._due = min(self._due, monotonic() + seconds)
            self._wake.set()

    @callback
    def _stop_watching(self) -> None:
        if self._unwatch:
            self._unwatch()
            self._unwatch = None

    def _watch(self) -> None:
        """Listen to the states of what is connected. Measurements wait their turn."""
        self._stop_watching()
        kinds = self.shared.kinds
        if states := [
            i for i in self._connected_entities() if kinds[i] not in MEASURED
        ]:
            self._unwatch = async_track_state_change_event(
                self.hass, states, self._on_change
            )

    def _connected_entities(self) -> list[str]:
        return [i for i, ids in self.shared.ids.items() if ids & self.connected]

    async def _send(self) -> None:
        try:
            while True:
                await self._until_due()
                self._reporting = True
                try:
                    if self.connection.error:
                        raise self.connection.error
                    await self._report()
                except CatalogError as err:
                    again = self._failed(err)
                    # An error ends the connection too, whichever side it is from.
                    await self.connection.close()
                    if not again:
                        return
                except Exception:
                    _LOGGER.exception("Could not put together what to send")
                    await self.connection.close()
                    self._failed(
                        CatalogError("internal", "See the log of Home Assistant")
                    )
                finally:
                    self._reporting = False
                    self._reported.set()
                    self._reported = asyncio.Event()
        finally:
            await self.connection.close()

    async def _until_due(self) -> None:
        """Wait for the next Report, or for the end of the connection."""
        while (left := self._due - monotonic()) > 0:
            self._wake.clear()
            if self.connection.error and not self._waiting:
                return
            await self._woken(left)

    async def _woken(self, seconds: float) -> None:
        """Wait so long, or until there is news. Tests put their clock here."""
        try:
            async with asyncio.timeout(seconds):
                await self._wake.wait()
        except TimeoutError:
            pass

    async def _connect(self) -> None:
        """Open a connection, if there is none and it is time to try."""
        if self.connection.is_open or monotonic() < self._next_open:
            return
        try:
            await self.connection.open(self._key)
        except CatalogError as err:
            # An older catalog, or something on the way that lets none through. What
            # else it may be, the Report says that now goes by itself.
            _LOGGER.debug("No connection: %s", err)
            self.no_connection = str(err)
            self._next_open = monotonic() + random.uniform(*WITHOUT)
            return
        self.no_connection = None
        self._opened = monotonic()
        self._new_run()

    async def _report(self) -> None:
        """Send one Report, if there is anything to say, and do what the answer says."""
        self._key = self.entry.data[CONF_KEY]
        await self._connect()
        self._last = monotonic()
        # Before sending, so that what changes meanwhile can move it forward.
        self._due = self._last + self._interval
        self._waiting = False
        if not self.connection.is_open and self._last >= self._next_full:
            self._all_devices = self._all_values = True
        body: dict[str, Any] = {
            "run": self._run,
            "number": self._number + 1,
            "sentAt": timestamp(dt_util.utcnow()),
            "connectedRevision": self._revision,
        }
        if not self._number:
            body["appVersion"] = self._version
        if not self.paused:
            if self._all_devices and self._all_values:
                self._next_full = self._last + HOUR
            self._add_devices(body)
            # Before it is there, so that what changes back meanwhile is news. After
            # an error all values are sent anyway.
            self._sent = self._add_values(body)
            # The catalog may ask for them again before it has answered.
            self._all_devices = self._all_values = False
        if self.connection.is_open:
            if self._number and "devices" not in body and "values" not in body:
                return  # its pings say that the house is there
            self._number += 1
            answer = await self.connection.report(body)
        else:
            self._number += 1
            answer = await call(self.hass, "Report", body, self._key)
        self._answered(answer)

    def _add_devices(self, body: dict[str, Any]) -> None:
        """Add the device list, if it is due or changed."""
        if not self._all_devices and not self._registry_changed:
            return
        self._registry_changed = False
        before = self.shared
        now = self.shared = self._look()
        self._watch()
        if len(now.devices) > MAX_DEVICES or len(now.places) > MAX_PLACES:
            raise CatalogError("too_large", "More is shared than the catalog takes")
        if self._all_devices or (before.devices, before.places) != (
            now.devices,
            now.places,
        ):
            body["devices"] = {"devices": now.devices, "places": now.places}

    def _add_values(self, body: dict[str, Any]) -> dict[str, dict[str, Any]]:
        """Add the values that are news, and return all as the catalog then has them."""
        kinds, states = self.shared.kinds, self.hass.states
        now = {i: value(i, kinds[i], states.get(i)) for i in self._connected_entities()}
        if len(now) > MAX_VALUES:
            raise CatalogError("too_large", "More is shared than the catalog takes")
        # What has gone, or says something else, is taken back only by all values.
        full = self._all_values or any(
            i not in now or now[i]["kind"] != old["kind"]
            for i, old in self._sent.items()
        )
        news = {i: v for i, v in now.items() if full or _is_news(self._sent.get(i), v)}
        if self._revision and (news or full):
            body["values"] = {"full": full, "values": list(news.values())}
        return {i: news.get(i) or self._sent[i] for i in now}

    def _answered(self, answer: dict[str, Any]) -> None:
        self.last_sent = dt_util.utcnow()
        self.last_error = self._failing_since = None
        self._failures = 0
        ir.async_delete_issue(self.hass, DOMAIN, "not_sending")
        for refused in answer.get("refused", []):
            _LOGGER.warning(
                "The catalog did not take %s: %s",
                refused.get("id"),
                refused.get("reason"),
            )
        self._interval = min(max(answer.get("intervalSeconds") or 60, 10), HOUR)
        self._all_devices |= answer.get("sendDevices", False)
        self._all_values |= answer.get("sendValues", False)
        if connected := answer.get("connected"):
            self._revision = connected.get("revision", "")
            self.connected = set(connected.get("ids", []))
            self._all_values = True
            self._watch()
        was, self.paused = self.paused, answer.get("paused", False)
        if was and not self.paused:
            self._new_run()
        if self._all_devices or self._all_values:
            self._soon(1)

    def _failed(self, err: CatalogError) -> bool:
        """Say what is wrong, and return whether to try again."""
        _LOGGER.debug("Report failed: %s", err)
        if err.code in ("restart", "paused"):
            # Nothing is wrong. While paused, the next one waits for the end of that.
            self.paused = err.code == "paused"
            self._new_run()
            self._due = monotonic() + random.uniform(0, RETURN)
            self._waiting = True
            return True
        self.last_error = str(err)
        if err.code == "unauthenticated":
            if self.entry.data.get(CONF_KEY) != self._key:
                return False  # connected again already, and about to be reloaded
            # Without a key, setting up the entry asks a person to connect again.
            data = {k: v for k, v in self.entry.data.items() if k != CONF_KEY}
            self.hass.config_entries.async_update_entry(self.entry, data=data)
            self.hass.config_entries.async_schedule_reload(self.entry.entry_id)
            return False
        if err.code == "aborted":
            self._tell("other_copy", "other_copy")
            return False
        self._new_run()
        self._failures += 1
        if err is self.connection.error:
            self._broke()
        else:
            # It may be that nothing can be reached, and not only no connection.
            self._next_open = 0.0
        self._failing_since = self._failing_since or monotonic()
        if err.code in ("too_large", "unimplemented"):
            self._tell("not_sending", err.code)
        elif monotonic() - self._failing_since >= QUIET:
            self._tell("not_sending", "not_sending", error=err.message)
        longest = min(
            LAST_RETRY, FIRST_RETRY * 2 ** min(max(self._failures, self._short) - 1, 10)
        )
        wait = random.uniform(longest / 2, longest)
        if err.code == "unimplemented":
            wait = HOUR
        self._due = monotonic() + min(max(wait, err.retry_after), HOUR)
        self._waiting = True
        return True

    def _broke(self) -> None:
        """Count how often a connection ended soon after it was opened."""
        if monotonic() - self._opened >= STEADY:
            self._short = 1
            return
        self._short += 1
        if self._short >= SHORT_ONES:
            self._short = SHORT_ONES - 1  # the next one gets one try
            self.no_connection = str(self.connection.error)
            self._next_open = monotonic() + random.uniform(*WITHOUT)

    def _tell(self, issue: str, text: str, **placeholders: str) -> None:
        """Show an issue under Settings, Repairs."""
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            issue,
            is_fixable=False,
            severity=ir.IssueSeverity.ERROR,
            translation_key=text,
            translation_placeholders=placeholders,
        )


def _is_news(sent: dict[str, Any] | None, now: dict[str, Any]) -> bool:
    """Return whether the catalog needs a value that it was sent before."""
    if sent is None or sent | {"at": ""} != now | {"at": ""}:
        return True
    newer = datetime.fromisoformat(now["at"]) - datetime.fromisoformat(sent["at"])
    return now["kind"] in MEASURED and "number" in now and newer >= CONFIRM
