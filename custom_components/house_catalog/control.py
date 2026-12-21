"""Commands: turning on and off the lights and switches that the house allows.

A command is signed by the catalog. What only passes it on can't make one, so nothing
in it counts before check() has seen the signature, and that it is for this connection,
now, and once. Then perform() asks the house's own list.
"""

import asyncio
import base64
from collections.abc import Collection
from dataclasses import dataclass
from datetime import datetime, timedelta
import json
import logging
import re
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from homeassistant.const import (
    ATTR_ASSUMED_STATE,
    SERVICE_TURN_OFF,
    SERVICE_TURN_ON,
    STATE_OFF,
    STATE_ON,
    STATE_UNAVAILABLE,
)
from homeassistant.core import Context, Event, HomeAssistant, callback
from homeassistant.helpers.event import async_track_state_change_event

from .const import COMMAND_KEYS, DOMAIN
from .shared import Shared

_LOGGER = logging.getLogger(__name__)

# What the signature covers, before the command itself.
PURPOSE = b"house.ingest.v1.Command\0"
# A command is good for seconds. One that is good for longer than this comes from
# another clock.
LONGEST = timedelta(seconds=60)
# Seconds that a device has to show what was asked for.
FOLLOW = 5

DONE = "OUTCOME_DONE"
SENT = "OUTCOME_SENT"
NO_CHANGE = "OUTCOME_NO_CHANGE"
UNAVAILABLE = "OUTCOME_UNAVAILABLE"
NOT_ALLOWED = "OUTCOME_NOT_ALLOWED"
EXPIRED = "OUTCOME_EXPIRED"
REFUSED = "OUTCOME_REFUSED"
FAILED = "OUTCOME_FAILED"


class Refusal(Exception):
    """A command that is not run."""

    def __init__(self, outcome: str, detail: str) -> None:
        """Say which outcome it has, and why."""
        super().__init__(detail)
        self.outcome = outcome
        self.detail = detail


@dataclass(frozen=True)
class Command:
    """What a signed command asks for."""

    id: str
    part: str
    by: str
    agent: bool
    # None is an action that this version doesn't know.
    on: bool | None


def unchecked_id(signed: dict[str, Any]) -> str | None:
    """Return the ID that a refusal is answered with. Nothing else may use it."""
    try:
        command_id = json.loads(base64.b64decode(signed["command"]))["id"]
    except KeyError, TypeError, ValueError, RecursionError:
        return None
    if isinstance(command_id, str) and 0 < len(command_id) <= 100:
        return command_id
    return None


def check(
    signed: dict[str, Any], source: str, run: str, now: datetime, used: Collection[str]
) -> Command:
    """Return the command, if the catalog made it for this connection, now and once."""
    try:
        key = base64.b64decode(COMMAND_KEYS[signed["keyId"]], validate=True)
        data = base64.b64decode(signed["command"], validate=True)
        signature = base64.b64decode(signed["signature"], validate=True)
        Ed25519PublicKey.from_public_bytes(key).verify(signature, PURPOSE + data)
    except (KeyError, TypeError, ValueError, InvalidSignature) as err:
        raise Refusal(REFUSED, "The signature is wrong or its key unknown") from err
    try:
        said = json.loads(data)
        command = Command(
            id=_text(said["id"]),
            part=_text(said.get("part", "")),
            by=_text(said.get("by", "")),
            agent=bool(said.get("agent")),
            on=said["on"] if isinstance(said.get("on"), bool) else None,
        )
        is_for = said["sourceId"], said["run"]
        # Without a time it is long past, as the protocol has it.
        expires = said.get("expiresAt")
        left = datetime.fromisoformat(expires) - now if expires else -LONGEST
    except (KeyError, TypeError, ValueError, RecursionError) as err:
        raise Refusal(REFUSED, "Not a command") from err
    if is_for[0] != source:
        raise Refusal(REFUSED, "It is for another source")
    if is_for[1] != run:
        raise Refusal(REFUSED, "It is for another connection")
    if left < timedelta(0):
        raise Refusal(EXPIRED, "It came too late, or the clock here is ahead")
    if left > LONGEST:
        raise Refusal(EXPIRED, "The clock here is behind")
    if command.id in used:
        raise Refusal(REFUSED, "It came before")
    return command


def _text(value: Any) -> str:
    if not isinstance(value, str):
        raise TypeError
    return value


def allowed(command: Command, shared: Shared, assistants: bool) -> str:
    """Return the entity to switch, if the house lets the catalog do that."""
    if command.on is None:
        raise Refusal(NOT_ALLOWED, "This version can only turn on and off")
    kind, _, entity_id = command.part.partition(":")
    if kind != "entity_id" or entity_id not in shared.operable:
        raise Refusal(NOT_ALLOWED, "The house does not allow this device")
    if command.agent and not assistants:
        raise Refusal(NOT_ALLOWED, "The house does not allow AI assistants")
    return entity_id


async def perform(
    hass: HomeAssistant, entity_id: str, command: Command
) -> tuple[str, str]:
    """Switch it, wait for what it shows, and return the outcome and a detail."""
    state = hass.states.get(entity_id)
    if state is None or state.state == STATE_UNAVAILABLE:
        return UNAVAILABLE, ""
    wanted = STATE_ON if command.on else STATE_OFF
    context = Context()
    # First, so that Home Assistant says of the change that it came from this.
    _say(hass, entity_id, state.name, command, context)
    changed = asyncio.Event()

    @callback
    def on_change(event: Event) -> None:
        old, new = event.data["old_state"], event.data["new_state"]
        if new and new.state == wanted and not (old and old.state == wanted):
            changed.set()

    @callback
    def shown() -> tuple[str, str]:
        now = hass.states.get(entity_id)
        if now and now.attributes.get(ATTR_ASSUMED_STATE):
            return SENT, ""  # what it shows is only what it was told
        return (DONE if now and now.state == wanted else NO_CHANGE), ""

    unwatch = async_track_state_change_event(hass, [entity_id], on_change)
    # A task of its own: a device that is slow to answer is not given up on after the
    # wait.
    switching = hass.async_create_background_task(
        hass.services.async_call(
            entity_id.partition(".")[0],
            SERVICE_TURN_ON if command.on else SERVICE_TURN_OFF,
            {"entity_id": entity_id},
            blocking=True,
            context=context,
        ),
        f"{DOMAIN} command",
    )
    switching.add_done_callback(_note_error)
    showing = hass.async_create_background_task(changed.wait(), f"{DOMAIN} wait")
    try:
        async with asyncio.timeout(FOLLOW):
            await asyncio.wait(
                (switching, showing), return_when=asyncio.FIRST_COMPLETED
            )
            if switching.done() and (err := switching.exception()):
                # Its text can have names and addresses of the house, so it stays here.
                return FAILED, f"{type(err).__name__}, see the log of Home Assistant"
            if shown()[0] == NO_CHANGE:
                await showing
            return shown()
    except TimeoutError:
        # It can have shown this all along, while the call goes on.
        return shown()
    finally:
        showing.cancel()
        unwatch()


@callback
def _note_error(switching: asyncio.Task[Any]) -> None:
    """Log what went wrong, also when nobody waits for it any more."""
    if not switching.cancelled() and (err := switching.exception()):
        _LOGGER.warning("Home Assistant could not run a command: %s", err)


def _say(
    hass: HomeAssistant, entity_id: str, name: str, command: Command, context: Context
) -> None:
    """Write a line in Activity."""
    by = re.sub(r"[\x00-\x1f\x7f-\x9f]", " ", command.by)[:100] or "somebody"
    if command.agent:
        by = f"an AI assistant for {by}"
    hass.bus.async_fire(
        "logbook_entry",  # the logbook's own event, which it shows as it is
        {
            "name": name,
            "message": f"was told to turn {'on' if command.on else 'off'} by {by} in House Catalog",
            "domain": DOMAIN,
            "entity_id": entity_id,
        },
        context=context,
    )
