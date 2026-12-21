"""What is sent, when, and what happens when something goes wrong."""

import asyncio
from collections.abc import Callable
from datetime import timedelta
from itertools import pairwise
import time

from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import area_registry as ar, issue_registry as ir
from homeassistant.util import dt as dt_util
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.components.diagnostics import (
    get_diagnostics_for_config_entry,
)

from custom_components.house_catalog import sender
from custom_components.house_catalog.const import DOMAIN
from custom_components.house_catalog.sender import _is_news

from .conftest import House
from .receiver import Receiver

LOCK = "lock.front_door"


async def until(what: Callable[[], object], seconds: float = 8) -> None:
    """Wait until something is so."""
    async with asyncio.timeout(seconds):
        while not what():
            await asyncio.sleep(0.02)


async def start(
    hass: HomeAssistant, entry: MockConfigEntry, receiver: Receiver
) -> None:
    """Set up the entry, and wait for the first values."""
    assert await hass.config_entries.async_setup(entry.entry_id)
    await until(lambda: receiver.value(LOCK))


async def test_start(
    hass: HomeAssistant, entry: MockConfigEntry, receiver: Receiver
) -> None:
    """Devices come first, then all values of what is connected."""
    await start(hass, entry, receiver)
    first, second = receiver.reports
    assert "values" not in first
    assert {d["name"] for d in first["devices"]["devices"]} == {
        "Front door",
        "Hall sensor",
        "Sink",
    }
    assert "devices" not in second
    assert second["values"]["full"] is True
    assert len(second["values"]["values"]) == 3
    assert receiver.value("sensor.hall_temperature")["number"] == 68.5
    assert "Bed" not in str(receiver.reports)
    assert "Shed" not in str(receiver.reports)


async def test_only_connected(
    hass: HomeAssistant, entry: MockConfigEntry, receiver: Receiver
) -> None:
    """A device without a record is listed, and its values are not sent."""
    receiver.records = set()
    assert await hass.config_entries.async_setup(entry.entry_id)
    await until(lambda: len(receiver.reports) == 2)
    assert receiver.reports[1]["values"] == {"full": True, "values": []}


LAMPS = [f"light.lamp_{number}" for number in range(20)]


@pytest.fixture
def lamps(hass: HomeAssistant, house: House) -> Callable[[str], None]:
    """Add lamps to the kitchen, and return what switches all of them."""
    for lamp in LAMPS:
        house.entity(lamp, "off", house.device(lamp, "Kitchen"))

    def switch(state: str) -> None:
        for lamp in LAMPS:
            hass.states.async_set(lamp, state)

    return switch


async def test_scene(
    hass: HomeAssistant,
    lamps: Callable[[str], None],
    entry: MockConfigEntry,
    receiver: Receiver,
) -> None:
    """Lights arrive when they are switched, many in one message."""
    await start(hass, entry, receiver)
    before = len(receiver.reports)
    lamps("on")
    await until(lambda: receiver.value(LAMPS[-1])["yes"], 5)
    assert len(receiver.reports) == before + 1
    assert len(receiver.reports[-1]["values"]["values"]) == len(LAMPS)
    # Only its brightness: the catalog doesn't get that.
    hass.states.async_set(LAMPS[0], "on", {"brightness": 100})
    await asyncio.sleep(3.5)
    assert len(receiver.reports) == before + 1


async def test_changed_back_meanwhile(
    hass: HomeAssistant,
    lamps: Callable[[str], None],
    entry: MockConfigEntry,
    receiver: Receiver,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """What changes back while a message is on its way is sent after it."""
    await start(hass, entry, receiver)
    send = sender.call

    async def slow(hass: HomeAssistant, *message: object) -> dict:
        monkeypatch.setattr(sender, "call", send)
        lamps("off")
        return await send(hass, *message)

    monkeypatch.setattr(sender, "call", slow)
    lamps("on")
    await until(lambda: receiver.value(LAMPS[0])["yes"])
    await until(lambda: not receiver.value(LAMPS[0])["yes"], 5)


async def test_flapping(
    hass: HomeAssistant,
    lamps: Callable[[str], None],
    entry: MockConfigEntry,
    receiver: Receiver,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """What switches all the time is sent now and then."""
    monkeypatch.setattr(sender, "GATHER", 0.1)
    monkeypatch.setattr(sender, "APART", 0.5)
    await start(hass, entry, receiver)
    # The answer to the first Report asks for the second at once.
    before = len(receiver.times) - 1
    for number in range(100):
        lamps("on" if number % 2 else "off")
        await asyncio.sleep(0.02)
    times = receiver.times[before:]
    assert len(times) > 2
    assert min(b - a for a, b in pairwise(times)) > 0.4


async def test_measured(
    hass: HomeAssistant, entry: MockConfigEntry, receiver: Receiver
) -> None:
    """A temperature waits, and goes with a lock that changed."""
    await start(hass, entry, receiver)
    hass.states.async_set(
        "sensor.hall_temperature", "70", {"unit_of_measurement": "°F"}
    )
    await asyncio.sleep(3.5)
    assert len(receiver.reports) == 2
    changed = time.monotonic()
    hass.states.async_set(LOCK, "unlocked")
    await until(lambda: receiver.value(LOCK).get("yes") is False)
    assert time.monotonic() - changed < 5
    assert receiver.reports[-1]["values"]["full"] is False
    assert len(receiver.reports[-1]["values"]["values"]) == 2


async def test_sign_of_life(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    receiver: Receiver,
) -> None:
    """With nothing to say it says so."""
    await start(hass, entry, receiver)
    due = entry.runtime_data
    due._due = 0.0
    due._wake.set()
    await until(lambda: len(receiver.reports) == 3)
    assert receiver.reports[-1].keys() == {
        "run",
        "number",
        "sentAt",
        "connectedRevision",
    }


async def test_gap(
    hass: HomeAssistant, entry: MockConfigEntry, receiver: Receiver
) -> None:
    """After a gap everything is sent again, as it is then."""
    await start(hass, entry, receiver)
    receiver.down = True
    hass.states.async_set(LOCK, "unlocked")
    await until(lambda: entry.runtime_data._failures >= 2)
    hass.states.async_set("binary_sensor.sink_leak", "on")
    assert receiver.value(LOCK)["yes"] is True
    before = len(receiver.reports)
    receiver.down = False
    await until(lambda: receiver.value("binary_sensor.sink_leak")["yes"])
    back = receiver.reports[before]
    assert back["number"] == 1
    assert back["run"] != receiver.reports[0]["run"]
    assert back["devices"]
    assert back["values"]["full"] is True
    assert receiver.value(LOCK)["yes"] is False


async def test_told_after_a_while(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    receiver: Receiver,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An issue is shown only when it goes on, and goes away by itself."""
    issues = ir.async_get(hass)
    await start(hass, entry, receiver)
    receiver.fail = "unavailable"
    hass.states.async_set(LOCK, "unlocked")
    await until(lambda: entry.runtime_data._failures)
    assert not issues.async_get_issue(DOMAIN, "not_sending")
    monkeypatch.setattr(sender, "QUIET", 0)
    await until(lambda: issues.async_get_issue(DOMAIN, "not_sending"))
    receiver.fail = None
    await until(lambda: not issues.async_get_issue(DOMAIN, "not_sending"))


async def test_revoked(
    hass: HomeAssistant, entry: MockConfigEntry, receiver: Receiver
) -> None:
    """A key that is not valid any more is deleted, and a person is asked."""
    await start(hass, entry, receiver)
    receiver.key = None
    hass.states.async_set(LOCK, "unlocked")
    await until(lambda: entry.state is ConfigEntryState.SETUP_ERROR)
    await hass.async_block_till_done()
    assert "key" not in entry.data
    assert [
        f["context"]["source"] for f in hass.config_entries.flow.async_progress()
    ] == [SOURCE_REAUTH]


async def test_other_copy(
    hass: HomeAssistant, entry: MockConfigEntry, receiver: Receiver
) -> None:
    """A second copy with the same key stops, and says so."""
    await start(hass, entry, receiver)
    receiver.fail = "aborted"
    hass.states.async_set(LOCK, "unlocked")
    await until(lambda: ir.async_get(hass).async_get_issue(DOMAIN, "other_copy"))
    receiver.fail = None
    before = len(receiver.reports)
    await asyncio.sleep(1)
    assert len(receiver.reports) == before
    await hass.config_entries.async_reload(entry.entry_id)
    await until(lambda: len(receiver.reports) > before)
    assert not ir.async_get(hass).async_get_issue(DOMAIN, "other_copy")


async def test_paused(
    hass: HomeAssistant, entry: MockConfigEntry, receiver: Receiver
) -> None:
    """While paused it only shows that it is there."""
    await start(hass, entry, receiver)
    receiver.paused = True
    hass.states.async_set(LOCK, "unlocked")
    await until(lambda: entry.runtime_data.paused)
    hass.states.async_set(LOCK, "locked")
    entry.runtime_data._due = 0.0
    entry.runtime_data._wake.set()
    count = len(receiver.reports)
    await until(lambda: len(receiver.reports) > count)
    assert "values" not in receiver.reports[-1]
    receiver.paused = False
    entry.runtime_data._due = 0.0
    entry.runtime_data._wake.set()
    await until(lambda: "devices" in receiver.reports[-1])
    assert receiver.reports[-1]["number"] == 1


async def test_asked_again(
    hass: HomeAssistant, entry: MockConfigEntry, receiver: Receiver
) -> None:
    """The catalog can ask for everything."""
    await start(hass, entry, receiver)
    receiver.answer = {
        "sendDevices": True,
        "sendValues": True,
        "refused": [{"id": "a:b", "reason": "x"}],
    }
    hass.states.async_set(LOCK, "unlocked")
    await until(lambda: "devices" in receiver.reports[-1] and len(receiver.reports) > 2)
    assert receiver.reports[-1]["values"]["full"] is True


async def test_registry(
    hass: HomeAssistant,
    house: House,
    entry: MockConfigEntry,
    receiver: Receiver,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A new device and a new name are sent, and a change that says nothing is not."""
    await start(hass, entry, receiver)
    soon = entry.runtime_data._soon
    monkeypatch.setattr(
        entry.runtime_data, "_soon", lambda seconds: soon(min(seconds, 0.2))
    )
    house.entity(
        "binary_sensor.window",
        "on",
        house.device("Window", "Kitchen"),
        original_device_class="window",
    )
    await until(lambda: receiver.value("binary_sensor.window"))
    ar.async_get(hass).async_update("kitchen", icon="mdi:stove")
    count = len(receiver.reports)
    await until(lambda: len(receiver.reports) > count)
    assert "devices" not in receiver.reports[-1]
    # It leaves the shared rooms: the list is shorter, and all values are sent.
    entity = house.device("Window", "Bedroom")
    await until(lambda: receiver.value("binary_sensor.window") is None)
    assert f"device_id:{entity}" not in str(receiver.devices)


async def test_too_much(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    receiver: Receiver,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Over the limit nothing is sent, rather than a part of it."""
    monkeypatch.setattr(sender, "MAX_DEVICES", 2)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await until(lambda: ir.async_get(hass).async_get_issue(DOMAIN, "not_sending"))
    assert receiver.reports == []


async def test_unload_and_remove(
    hass: HomeAssistant, entry: MockConfigEntry, receiver: Receiver
) -> None:
    """Nothing runs after unloading, and removing gives up the key."""
    await start(hass, entry, receiver)
    assert await hass.config_entries.async_unload(entry.entry_id)
    before = len(receiver.reports)
    hass.states.async_set(LOCK, "unlocked")
    await asyncio.sleep(2)
    assert len(receiver.reports) == before
    await hass.config_entries.async_remove(entry.entry_id)
    assert receiver.disconnected


async def test_remove_while_down(
    hass: HomeAssistant, entry: MockConfigEntry, receiver: Receiver
) -> None:
    """It can be removed when the catalog is not there."""
    await start(hass, entry, receiver)
    receiver.down = True
    await hass.config_entries.async_remove(entry.entry_id)
    assert not hass.config_entries.async_entries(DOMAIN)


async def test_no_redirect(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    receiver: Receiver,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A redirect is an error, and the key does not follow it."""
    monkeypatch.setattr(
        "custom_components.house_catalog.api.SERVICE", "/approve?client_id=x&"
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await until(lambda: entry.runtime_data.last_error)
    assert "HTTP status" in entry.runtime_data.last_error


async def test_diagnostics(
    hass: HomeAssistant, hass_client, entry: MockConfigEntry, receiver: Receiver
) -> None:
    """Diagnostics have no key and no name of the house."""
    await start(hass, entry, receiver)
    found = await get_diagnostics_for_config_entry(hass, hass_client, entry)
    assert found["devices"] == found["connected"] == 3
    assert found["has_key"] is True
    for private in ("hcsk_", "Larkspur", "Front", "front_door"):
        assert private not in str(found)


def test_is_news() -> None:
    """A measurement is confirmed now and then, a state is not."""
    now = dt_util.utcnow()

    def at(minutes: int, **more: object) -> dict:
        return {"id": "a", "at": (now + timedelta(minutes=minutes)).isoformat()} | more

    warm = {"kind": "KIND_TEMPERATURE", "number": 20}
    locked = {"kind": "KIND_LOCKED", "yes": True}
    assert _is_news(None, at(0, **locked))
    assert not _is_news(at(0, **locked), at(600, **locked))
    assert _is_news(at(0, **locked), at(0, **(locked | {"yes": False})))
    assert not _is_news(at(0, **warm), at(29, **warm))
    assert _is_news(at(0, **warm), at(30, **warm))
