"""Commands: which are run, and what is answered."""

import asyncio
import base64
from collections.abc import Callable
from dataclasses import asdict
from datetime import datetime, timedelta
import json
from pathlib import Path
import secrets

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from google.protobuf import json_format
from homeassistant.components.logbook.const import EVENT_LOGBOOK_ENTRY
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util import dt as dt_util
import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_capture_events,
)

from custom_components.house_catalog import const, control, sender
from custom_components.house_catalog.const import DOMAIN
from custom_components.house_catalog.shared import shared, timestamp

from .conftest import House
from .receiver import Receiver, pb
from .test_sender import until

LAMP, OTHER, PLUG = "light.hall_lamp", "light.sink_lamp", "switch.kettle"
LOCK = "lock.front_door"


EXAMPLES = json.loads(
    (Path(__file__).parent.parent / "protocol/commands.json").read_text()
)


@pytest.mark.parametrize("example", EXAMPLES["examples"], ids=lambda e: e["name"])
def test_example(
    hass: HomeAssistant, house: House, monkeypatch: pytest.MonkeyPatch, example: dict
) -> None:
    """The catalog's own signed examples end as it expects."""
    for name, key in EXAMPLES["keys"].items():
        monkeypatch.setitem(const.COMMAND_KEYS, name, key)
    for entity_id in ("light.hall", "light.not_allowed", "light.other", "switch.fan"):
        house.entity(entity_id, "off", house.device(entity_id, "Hall"))
    json_format.ParseDict(example["message"], pb.ToHouse())
    allows = EXAMPLES["allowed"]
    control_list = [
        part.removeprefix("entity_id:") for part, it in allows.items() if "onOff" in it
    ]
    assert LOCK in control_list
    signed = example["message"]["command"]
    assert control.unchecked_id(signed)
    try:
        command = control.check(
            signed,
            EXAMPLES["sourceId"],
            EXAMPLES["run"],
            datetime.fromisoformat(EXAMPLES["now"]),
            EXAMPLES["before"],
        )
        # The house has one setting for all devices, and the examples one for each.
        assistants = allows.get(command.part, {}).get("agents", False)
        now = shared(hass, ["hall"], control_list, assistants)
        control.allowed(command, now, assistants)
    except control.Refusal as err:
        assert err.outcome == example.get("outcome")
    else:
        assert asdict(command) == example.get("asks")


class Catalog:
    """Signs commands, as the web app does."""

    def __init__(self, receiver: Receiver) -> None:
        self.key = Ed25519PrivateKey.generate()
        self.receiver = receiver

    def public(self) -> str:
        return base64.b64encode(self.key.public_key().public_bytes_raw()).decode()

    def sign(self, on: bool | None = True, seconds: float = 10, **said: object) -> dict:
        """Return a signed command for the open connection."""
        command = {
            "id": secrets.token_hex(16),
            "sourceId": self.receiver.source,
            "run": self.receiver.run[0],
            "expiresAt": timestamp(dt_util.utcnow() + timedelta(seconds=seconds)),
            "part": f"entity_id:{LAMP}",
            "by": "Ada",
        } | said
        if on is not None:
            command["on"] = on
        return self.signed(json.dumps(command).encode())

    def signed(self, data: bytes) -> dict:
        return {
            "command": base64.b64encode(data).decode(),
            "signature": base64.b64encode(
                self.key.sign(b"house.ingest.v1.Command\0" + data)
            ).decode(),
            "keyId": "test",
        }

    async def send(self, signed: dict | None = None, **said: object) -> dict:
        """Send one and return its result."""
        before = len(self.receiver.results)
        await self.receiver.command(signed or self.sign(**said))
        await until(lambda: len(self.receiver.results) > before)
        return self.receiver.results[before]


class Lamps:
    """The services light and switch, with devices that do as they are told."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self.calls: list[tuple[str, str]] = []
        self.follows = True
        self.takes: dict[str, float] = {}
        self.go = asyncio.Event()  # a test clears it to hold the devices up
        self.go.set()
        self.error: Exception | None = None
        for domain in ("light", "switch", "lock"):
            for service in ("turn_on", "turn_off", "lock", "unlock"):
                hass.services.async_register(domain, service, self.call)

    async def call(self, call: ServiceCall) -> None:
        entity_id = call.data["entity_id"]
        self.calls.append((entity_id, call.service))
        await asyncio.sleep(self.takes.get(entity_id, 0))
        await self.go.wait()
        if self.error:
            raise self.error
        if self.follows:
            state = self.hass.states.get(entity_id)
            self.hass.states.async_set(
                entity_id,
                call.service.removeprefix("turn_"),
                state.attributes,
                context=call.context,
            )


@pytest.fixture
def catalog(receiver: Receiver, monkeypatch: pytest.MonkeyPatch) -> Catalog:
    it = Catalog(receiver)
    monkeypatch.setitem(const.COMMAND_KEYS, "test", it.public())
    monkeypatch.setattr(control, "FOLLOW", 0.5)
    return it


@pytest.fixture
async def lamps(
    hass: HomeAssistant,
    house: House,
    entry: MockConfigEntry,
    receiver: Receiver,
    catalog: Catalog,
) -> Lamps:
    """Add lamps, let the catalog operate two of them, and connect."""
    house.entity(LAMP, "off", house.device("Hall lamp", "Hall"))
    house.entity(OTHER, "off", house.device("Sink lamp", "Kitchen"))
    house.entity(PLUG, "off", house.device("Kettle", "Kitchen"))
    house.entity("light.no_device", "off", room="Hall")
    hass.config_entries.async_update_entry(
        entry,
        # More than the form lets through.
        options={**entry.options, "control": [LAMP, PLUG, LOCK, "light.bed"]},
    )
    it = Lamps(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await until(lambda: receiver.value(LAMP))
    return it


async def test_on_and_off(
    hass: HomeAssistant, lamps: Lamps, receiver: Receiver, catalog: Catalog
) -> None:
    """The new state arrives first, then the result, and Activity has the person."""
    said = async_capture_events(hass, EVENT_LOGBOOK_ENTRY)
    changes = async_capture_events(hass, "state_changed")
    for on in (True, False):
        signed = catalog.sign(on=on)
        result = await catalog.send(signed)
        command = json.loads(base64.b64decode(signed["command"]))
        assert result == {"id": command["id"], "outcome": "OUTCOME_DONE"}
        assert receiver.value(LAMP)["yes"] is on
        assert receiver.order[-2:] == ["report", "result"]
    assert lamps.calls == [(LAMP, "turn_on"), (LAMP, "turn_off")]
    assert (await catalog.send(part=f"entity_id:{PLUG}"))["outcome"] == "OUTCOME_DONE"
    assert [event.data["message"] for event in said] == [
        "was told to turn on by Ada in House Catalog",
        "was told to turn off by Ada in House Catalog",
        "was told to turn on by Ada in House Catalog",
    ]
    assert said[0].data["entity_id"] == LAMP
    assert said[0].context.id == changes[0].context.id


async def test_already_on(
    hass: HomeAssistant, lamps: Lamps, receiver: Receiver, catalog: Catalog
) -> None:
    """It is told all the same, and there is no new state to send."""
    before = len(receiver.reports)
    assert (await catalog.send(on=False))["outcome"] == "OUTCOME_DONE"
    assert lamps.calls == [(LAMP, "turn_off")]
    assert len(receiver.reports) == before


async def _refused(
    lamps: Lamps, catalog: Catalog, outcome: str, signed: dict | None = None, **said
) -> None:
    result = await catalog.send(signed, **said)
    assert result["outcome"] == f"OUTCOME_{outcome}"
    assert result["detail"]
    assert lamps.calls == []


async def test_wrong_signature(
    lamps: Lamps, catalog: Catalog, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Another key, another key ID, changed bytes and no signature."""
    other = Catalog(catalog.receiver)
    await _refused(lamps, catalog, "REFUSED", other.sign())
    await _refused(lamps, catalog, "REFUSED", catalog.sign() | {"keyId": "other"})
    good, better = catalog.sign(on=False), catalog.sign()
    await _refused(lamps, catalog, "REFUSED", good | {"command": better["command"]})
    await _refused(
        lamps, catalog, "REFUSED", {k: v for k, v in good.items() if k != "signature"}
    )
    bare = catalog.sign()
    data = base64.b64decode(bare["command"])
    bare["signature"] = base64.b64encode(catalog.key.sign(data)).decode()
    await _refused(lamps, catalog, "REFUSED", bare)
    # As it is before the production key is there.
    monkeypatch.delitem(const.COMMAND_KEYS, "test")
    await _refused(lamps, catalog, "REFUSED")


async def test_another_house_or_run(lamps: Lamps, catalog: Catalog) -> None:
    await _refused(lamps, catalog, "REFUSED", sourceId="another")
    await _refused(lamps, catalog, "REFUSED", run="0" * 32)


async def test_old_run(
    hass: HomeAssistant,
    lamps: Lamps,
    receiver: Receiver,
    catalog: Catalog,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A command of the connection before is worthless."""
    monkeypatch.setattr(sender, "RETURN", 0)
    signed, before = catalog.sign(), len(receiver.reports)
    await receiver.close("restart")
    await until(lambda: receiver.socket and len(receiver.reports) > before)
    await _refused(lamps, catalog, "REFUSED", signed)


async def test_time(lamps: Lamps, catalog: Catalog) -> None:
    """Too late, too far ahead, and no time at all."""
    await _refused(lamps, catalog, "EXPIRED", seconds=-0.1)
    await _refused(lamps, catalog, "EXPIRED", seconds=70)
    await _refused(lamps, catalog, "EXPIRED", expiresAt=None)
    for at in ("soon", 5, "2030-05-04T09:00:00"):
        await _refused(lamps, catalog, "REFUSED", expiresAt=at)


async def test_repeated(lamps: Lamps, catalog: Catalog) -> None:
    signed = catalog.sign()
    assert (await catalog.send(signed))["outcome"] == "OUTCOME_DONE"
    assert (await catalog.send(signed))["outcome"] == "OUTCOME_REFUSED"
    assert len(lamps.calls) == 1


@pytest.mark.parametrize(
    "part",
    [
        f"entity_id:{OTHER}",  # shared, and not on the list
        f"entity_id:{LOCK}",  # on the list, and a lock
        "entity_id:light.bed",  # on the list, and not shared
        "entity_id:light.made_up",
        LAMP,
        "device_id:x",
        "",
    ],
)
async def test_not_allowed(lamps: Lamps, catalog: Catalog, part: str) -> None:
    await _refused(lamps, catalog, "NOT_ALLOWED", part=part)


async def test_unknown_action(lamps: Lamps, catalog: Catalog) -> None:
    await _refused(lamps, catalog, "NOT_ALLOWED", on=None)
    await _refused(lamps, catalog, "NOT_ALLOWED", on=None, brightness=50)


async def test_no_longer_shared(
    hass: HomeAssistant, house: House, lamps: Lamps, catalog: Catalog
) -> None:
    """It counts at once, before the new list of devices is sent."""
    house.device("Hall lamp", "Bedroom")
    await _refused(lamps, catalog, "NOT_ALLOWED")


async def test_assistants(
    hass: HomeAssistant,
    lamps: Lamps,
    entry: MockConfigEntry,
    receiver: Receiver,
    catalog: Catalog,
) -> None:
    """They need a setting of their own, and Activity says that it was one."""
    said = async_capture_events(hass, "logbook_entry")
    await _refused(lamps, catalog, "NOT_ALLOWED", agent=True)
    assert not said
    assert _operable(receiver) == {
        f"entity_id:{LAMP}": {"onOff": True, "agents": False},
        f"entity_id:{PLUG}": {"onOff": True, "agents": False},
    }
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, "assistants": True}
    )
    before = len(receiver.reports)
    await hass.config_entries.async_reload(entry.entry_id)
    await until(lambda: len(receiver.reports) == before + 2)
    assert _operable(receiver)[f"entity_id:{LAMP}"]["agents"] is True
    assert (await catalog.send(agent=True))["outcome"] == "OUTCOME_DONE"
    assert "by an AI assistant for Ada in" in said[0].data["message"]


def _operable(receiver: Receiver) -> dict[str, dict]:
    things = [*receiver.devices, *receiver.parts()]
    return {t["id"]: t["operable"] for t in things if "operable" in t}


async def test_no_feedback(hass: HomeAssistant, lamps: Lamps, catalog: Catalog) -> None:
    """What such a device shows is only what it was told."""
    hass.states.async_set(LAMP, "off", {"assumed_state": True})
    assert (await catalog.send())["outcome"] == "OUTCOME_SENT"
    lamps.follows = False
    assert (await catalog.send(on=False))["outcome"] == "OUTCOME_SENT"


async def test_no_change(lamps: Lamps, catalog: Catalog) -> None:
    lamps.follows = False
    assert (await catalog.send())["outcome"] == "OUTCOME_NO_CHANGE"
    assert lamps.calls == [(LAMP, "turn_on")]


async def test_late_state(
    hass: HomeAssistant, lamps: Lamps, receiver: Receiver, catalog: Catalog
) -> None:
    """The device shows it only after the call."""
    lamps.follows = False
    hass.loop.call_later(0.3, hass.states.async_set, LAMP, "on")
    assert (await catalog.send())["outcome"] == "OUTCOME_DONE"
    assert receiver.value(LAMP)["yes"] is True


async def test_unavailable(hass: HomeAssistant, lamps: Lamps, catalog: Catalog) -> None:
    for gone in (lambda: hass.states.async_set(LAMP, "unavailable"), _remove(hass)):
        gone()
        assert (await catalog.send())["outcome"] == "OUTCOME_UNAVAILABLE"
    assert lamps.calls == []


def _remove(hass: HomeAssistant) -> Callable[[], object]:
    return lambda: hass.states.async_remove(LAMP)


async def test_error(
    lamps: Lamps, catalog: Catalog, caplog: pytest.LogCaptureFixture
) -> None:
    """What went wrong is in the log here. Its text can say something of the house."""
    lamps.error = HomeAssistantError("No route to the hall")
    result = await catalog.send()
    assert result["outcome"] == "OUTCOME_FAILED"
    assert "hall" not in result["detail"]
    assert "No route to the hall" in caplog.text


async def test_slow_device(
    hass: HomeAssistant, lamps: Lamps, receiver: Receiver, catalog: Catalog
) -> None:
    """It holds up neither reports nor another command, and is not given up on."""
    lamps.takes[LAMP] = 1
    await receiver.command(catalog.sign())
    await until(lambda: lamps.calls)
    result = await catalog.send(part=f"entity_id:{PLUG}")
    assert result["outcome"] == "OUTCOME_DONE"
    assert hass.states.is_state(LAMP, "off")
    await until(lambda: len(receiver.results) == 2)
    assert receiver.results[1]["outcome"] == "OUTCOME_NO_CHANGE"
    await until(lambda: receiver.value(LAMP)["yes"], 5)


async def test_line_breaks(
    hass: HomeAssistant,
    lamps: Lamps,
    receiver: Receiver,
    catalog: Catalog,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The result of a command goes over its own connection or not at all."""
    monkeypatch.setattr(sender, "RETURN", 0)
    lamps.go.clear()
    await receiver.command(catalog.sign())
    await until(lambda: lamps.calls)
    running = [t for t in asyncio.all_tasks() if t.get_name() == f"{DOMAIN} command"]
    assert running
    before = len(receiver.reports)
    await receiver.close("restart")
    await until(lambda: receiver.socket and len(receiver.reports) > before)
    lamps.go.set()
    async with asyncio.timeout(8):
        await asyncio.gather(*running)
    # A result of the first would arrive before that of the second.
    second = catalog.sign(part=f"entity_id:{PLUG}")
    await receiver.command(second)
    await until(lambda: receiver.results)
    command = json.loads(base64.b64decode(second["command"]))
    assert receiver.results == [{"id": command["id"], "outcome": "OUTCOME_DONE"}]


async def test_without_a_record(
    lamps: Lamps, receiver: Receiver, catalog: Catalog
) -> None:
    """Nobody wants its state, so only the result is sent."""
    receiver.records = set()
    await receiver.changed()
    await until(lambda: not receiver.values)
    before = len(receiver.reports)
    assert (await catalog.send())["outcome"] == "OUTCOME_DONE"
    assert len(receiver.reports) == before


async def test_not_a_command(
    hass: HomeAssistant, lamps: Lamps, receiver: Receiver, catalog: Catalog
) -> None:
    """Whatever comes, the connection stays."""
    for data in (b"[]", b"1", b"\xff", b"{}", b'{"id": 5}', b"[" * 100_000):
        await receiver.command(catalog.signed(data))
    for odd in ('{"command": {}}', '{"command": 1}', '{"command": {"keyId": []}}'):
        await receiver.socket.send_str(odd)
    assert (await catalog.send())["outcome"] == "OUTCOME_DONE"
    assert len(receiver.results) == len(receiver.opened) == 1


def test_operable(hass: HomeAssistant, house: House) -> None:
    """The list alone counts, and only for lights and switches that are shared."""
    house.entity("light.no_device", "off", room="Hall")
    assert not shared(hass, ["hall"]).operable
    now = shared(hass, ["hall"], ["light.no_device", LOCK, "light.bed"], True)
    assert now.operable == {"light.no_device"}
    (device,) = [d for d in now.devices if "operable" in d]
    assert device["id"] == "entity_id:light.no_device"
    assert device["operable"] == {"onOff": True, "agents": True}


def test_production_key() -> None:
    """Every key that ships is one."""
    for key in const.COMMAND_KEYS.values():
        assert len(base64.b64decode(key, validate=True)) == 32
