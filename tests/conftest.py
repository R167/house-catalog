"""An invented house, and a receiver that listens to it."""

import asyncio
from collections.abc import AsyncGenerator, Callable

from aiohttp.test_utils import TestServer
from homeassistant.core import HomeAssistant
from homeassistant.helpers import (
    area_registry as ar,
    device_registry as dr,
    entity_registry as er,
    floor_registry as fr,
)
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.house_catalog import api, config_flow, sender
from custom_components.house_catalog.const import DOMAIN
from custom_components.house_catalog.sender import Sender

from .receiver import Receiver


@pytest.fixture(autouse=True)
def custom(enable_custom_integrations: None) -> None:
    """Load custom_components."""


class Clock:
    """The sender's clock. It stands still until a test moves it."""

    # The longest wait that until() passes over. A minute without news is longer.
    SOON = 30

    def __init__(self) -> None:
        """Begin at some time."""
        self.now = 1000.0
        self.waiting: Sender | None = None  # the one that waits for its time

    async def woken(self, it: Sender) -> None:
        """Take the place of Sender._woken, and wait for the test."""
        self.waiting = it
        try:
            await it._wake.wait()
        finally:
            self.waiting = None

    async def move(self, seconds: float) -> None:
        """Let time pass, and wait until what is due by then has been sent."""
        await self._idle()
        self.now += seconds
        self.waiting._wake.set()
        await self._idle()

    async def _idle(self) -> None:
        async with asyncio.timeout(8):
            while not self.waiting or self.waiting._wake.is_set():
                await asyncio.sleep(0.001)

    def skip(self) -> None:
        """Go on to what the sender waits for, if that is soon."""
        it = self.waiting
        if it and not it._wake.is_set() and 0 < it._due - self.now <= self.SOON:
            self.now = it._due
            it._wake.set()


clock = Clock()


@pytest.fixture(autouse=True)
def _clock(monkeypatch: pytest.MonkeyPatch) -> None:
    """Start the clock anew, and have the sender go by it."""
    clock.__init__()
    monkeypatch.setattr(sender, "monotonic", lambda: clock.now)
    monkeypatch.setattr(Sender, "_woken", lambda it, _seconds: clock.woken(it))


async def until(what: Callable[[], object], seconds: float = 8) -> None:
    """Wait until something is so, without the time that the sender lets pass."""
    async with asyncio.timeout(seconds):
        while not what():
            clock.skip()
            await asyncio.sleep(0.005)


@pytest.fixture
async def receiver(
    socket_enabled: None, monkeypatch: pytest.MonkeyPatch
) -> AsyncGenerator[Receiver]:
    """Start a receiver, and fail the test if a message broke the protocol."""
    it = Receiver()
    server = TestServer(it.app())
    await server.start_server()
    address = str(server.make_url("")).rstrip("/")
    monkeypatch.setattr(api, "ADDRESS", address)
    monkeypatch.setattr(config_flow, "ADDRESS", address)
    yield it
    it.down = True  # the server waits for an open connection
    if it.socket:
        await it.close("restart")
    await server.close()
    assert it.wrong == []


class House:
    """Fills Home Assistant's registries and states."""

    def __init__(self, hass: HomeAssistant) -> None:
        """Make the rooms."""
        self.hass = hass
        self.source = MockConfigEntry(domain="demo")
        self.source.add_to_hass(hass)
        floor = fr.async_get(hass).async_create("Ground floor", level=0)
        self.rooms = {
            name: ar.async_get(hass).async_create(name, floor_id=floor.floor_id).id
            for name in ("Hall", "Kitchen", "Bedroom")
        }

    def integration(self, domain: str) -> MockConfigEntry:
        """Add another integration."""
        source = MockConfigEntry(domain=domain)
        source.add_to_hass(self.hass)
        return source

    def device(
        self,
        name: str,
        room: str | None = None,
        source: MockConfigEntry | None = None,
        **more: object,
    ) -> str:
        """Add a device and return its ID."""
        source = source or self.source
        registry = dr.async_get(self.hass)
        device = registry.async_get_or_create(
            config_entry_id=source.entry_id,
            identifiers={(source.domain, name)},
            name=name,
            **more,
        )
        if room:
            registry.async_update_device(device.id, area_id=self.rooms[room])
        return device.id

    def entity(
        self,
        entity_id: str,
        state: str | None,
        device_id: str | None = None,
        room: str | None = None,
        platform: str | None = None,
        source: MockConfigEntry | None = None,
        attributes: dict | None = None,
        **more: object,
    ) -> None:
        """Add an entity and its state."""
        domain, name = entity_id.split(".")
        source = source or self.source
        registry = er.async_get(self.hass)
        entry = registry.async_get_or_create(
            domain,
            platform or source.domain,
            name,
            suggested_object_id=name,
            device_id=device_id,
            config_entry=source,
            original_name=name.replace("_", " ").capitalize(),
            **more,
        )
        assert entry.entity_id == entity_id
        if room:
            registry.async_update_entity(entity_id, area_id=self.rooms[room])
        if state is not None:
            self.hass.states.async_set(entity_id, state, attributes)


@pytest.fixture
def house(hass: HomeAssistant) -> House:
    """Return a house with a bit of everything."""
    it = House(hass)
    lock = it.device(
        "Front door",
        "Hall",
        serial_number="A-1001",
        manufacturer="Acme",
        connections={("mac", "02:00:5E:10:00:01")},
    )
    it.entity("lock.front_door", "locked", lock)
    it.entity("sensor.front_door_battery", "81", lock, original_device_class="battery")
    it.entity(
        "sensor.hall_temperature",
        "68.5",
        it.device("Hall sensor", "Hall"),
        original_device_class="temperature",
        attributes={"unit_of_measurement": "°F"},
    )
    it.entity(
        "binary_sensor.sink_leak",
        "off",
        it.device("Sink", "Kitchen"),
        original_device_class="moisture",
    )
    it.entity("light.bed", "on", it.device("Bed light", "Bedroom"))
    it.entity("light.shed", "off", it.device("Shed light"))
    return it


@pytest.fixture
def entry(hass: HomeAssistant, house: House, receiver: Receiver) -> MockConfigEntry:
    """Return an entry that is connected and shares Hall and Kitchen."""
    receiver.key = "hcsk_" + "a" * 43
    it = MockConfigEntry(
        domain=DOMAIN,
        title="Larkspur Lane",
        data={
            "key": receiver.key,
            "source_id": receiver.source,
            "house": "Larkspur Lane",
        },
        options={"rooms": [house.rooms["Hall"], house.rooms["Kitchen"]]},
    )
    it.add_to_hass(hass)
    return it
