"""What is shared, and what never is."""

from homeassistant.core import HomeAssistant, State
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.entity import EntityCategory
import pytest

from custom_components.house_catalog.shared import rooms, shared, value

from .conftest import House


def test_devices(hass: HomeAssistant, house: House) -> None:
    """A device has its identity, its room and the parts that are shared."""
    now = shared(hass, [house.rooms["Hall"]])
    lock = next(d for d in now.devices if d["name"] == "Front door")
    part = lock["parts"][0]
    assert part.pop("stableId")
    assert lock.pop("id").startswith("device_id:")
    assert lock == {
        "name": "Front door",
        "type": "DEVICE_TYPE_LOCK",
        "make": "Acme",
        "serial": "A-1001",
        "macs": ["02:00:5e:10:00:01"],
        "place": "area_id:hall",
        "parts": [{"id": "entity_id:lock.front_door", "name": "Front door"}],
    }
    assert now.places == [
        {
            "id": "floor_id:ground_floor",
            "name": "Ground floor",
            "type": "PLACE_TYPE_FLOOR",
            "level": 0,
        },
        {
            "id": "area_id:hall",
            "name": "Hall",
            "type": "PLACE_TYPE_AREA",
            "floor": "floor_id:ground_floor",
        },
    ]
    assert set(now.kinds) == {"lock.front_door", "sensor.hall_temperature"}


def test_never_shared(hass: HomeAssistant, house: House) -> None:
    """Private things are left out in every room."""
    before = set(shared(hass, ["hall", "no_area"]).kinds)
    camera = house.device("Doorbell", "Hall")
    house.entity("camera.doorbell", "streaming", camera)
    house.entity(
        "binary_sensor.doorbell_motion", "on", camera, original_device_class="motion"
    )
    house.entity(
        "binary_sensor.doorbell_presence",
        "on",
        camera,
        original_device_class="occupancy",
    )
    house.entity("alarm_control_panel.home", "armed_away", room="Hall")
    house.entity("person.sam", "home", room="Hall")
    house.entity("calendar.family", "on", room="Hall")
    house.entity("todo.shopping", "3", room="Hall")
    house.entity("sensor.sam_steps", "4000", room="Hall")
    # A phone: its battery has a temperature, and it is tracked.
    phone = house.device("Sam's phone", "Hall")
    house.entity("device_tracker.phone", "home", phone)
    house.entity(
        "sensor.phone_temperature", "31", phone, original_device_class="temperature"
    )
    house.entity(
        "sensor.tablet_temperature",
        "31",
        house.device("Tablet", "Hall"),
        platform="mobile_app",
        original_device_class="temperature",
    )
    # What a person hid or switched off, and settings of a device.
    house.entity(
        "switch.hidden", "on", room="Hall", hidden_by=er.RegistryEntryHider.USER
    )
    house.entity(
        "switch.disabled", None, room="Hall", disabled_by=er.RegistryEntryDisabler.USER
    )
    house.entity(
        "switch.child_lock", "on", camera, entity_category=EntityCategory.CONFIG
    )
    house.entity("light.all_lights", "on", room="Hall", platform="group")
    weather = house.device("Forecast", "Hall", entry_type=dr.DeviceEntryType.SERVICE)
    house.entity("sensor.outside", "12", weather, original_device_class="temperature")
    assert set(shared(hass, ["hall", "no_area"]).kinds) == before


def test_rooms(hass: HomeAssistant, house: House) -> None:
    """An entity can be in another room than its device."""
    assert rooms(hass) == {"hall": 2, "kitchen": 1, "bedroom": 1, "no_area": 1}
    strip = house.device("Power strip", "Bedroom")
    house.entity("switch.strip_1", "on", strip)
    house.entity("switch.strip_2", "on", strip, room="Kitchen")
    now = shared(hass, ["kitchen"])
    device = next(d for d in now.devices if d["name"] == "Power strip")
    assert "place" not in device
    assert [(p["id"], p["place"]) for p in device["parts"]] == [
        ("entity_id:switch.strip_2", "area_id:kitchen")
    ]
    assert "Bedroom" not in str(now.places)


def test_no_device(hass: HomeAssistant, house: House) -> None:
    """An entity without a device is a device by itself."""
    house.entity("switch.pump", "on", room="Kitchen")
    now = shared(hass, ["kitchen"])
    pump = next(d for d in now.devices if d["id"] == "entity_id:switch.pump")
    assert pump["type"] == "DEVICE_TYPE_SMART_DEVICE"
    assert pump["place"] == "area_id:kitchen"
    assert pump["stableId"]


def test_child_device(hass: HomeAssistant, house: House) -> None:
    """A child device is a part of its parent."""
    strip = house.device("Strip", "Kitchen")
    child = dr.async_get(hass).async_get_or_create_child(
        config_entry_id=house.source.entry_id,
        parent_device_id=strip,
        identifiers={("demo", "Strip 1")},
        name="Socket 1",
    )
    house.entity("switch.socket_1", "on", child.id)
    now = shared(hass, ["kitchen"])
    device = next(d for d in now.devices if d["name"] == "Strip")
    assert [p["id"] for p in device["parts"]] == [
        f"device_id:{child.id}",
        "entity_id:switch.socket_1",
    ]
    assert now.ids["switch.socket_1"] == {
        f"device_id:{strip}",
        f"device_id:{child.id}",
        "entity_id:switch.socket_1",
    }


def test_names(hass: HomeAssistant, house: House) -> None:
    """A name is cut to what the protocol allows."""
    house.entity("light.long", "on", house.device("Lamp\n" + "x" * 300, "Kitchen"))
    name = next(
        d["name"] for d in shared(hass, ["kitchen"]).devices if d["name"][0] == "L"
    )
    assert len(name) == 200
    assert "\n" not in name


@pytest.mark.parametrize(
    ("entity_id", "kind", "state", "attributes", "expected"),
    [
        ("lock.a", "KIND_LOCKED", "locked", {}, {"yes": True}),
        ("lock.a", "KIND_LOCKED", "open", {}, {"yes": False}),
        ("lock.a", "KIND_LOCKED", "jammed", {}, {"word": "jammed"}),
        ("lock.a", "KIND_LOCKED", "unknown", {}, {"missing": "MISSING_UNKNOWN"}),
        (
            "lock.a",
            "KIND_LOCKED",
            "unavailable",
            {},
            {"missing": "MISSING_UNAVAILABLE"},
        ),
        ("binary_sensor.a", "KIND_LOCKED", "on", {}, {"yes": False}),
        ("binary_sensor.a", "KIND_WET", "on", {}, {"yes": True}),
        ("cover.a", "KIND_OPEN", "opening", {}, {"word": "opening"}),
        ("cover.a", "KIND_SHADE", "closed", {}, {"yes": False}),
        ("light.a", "KIND_ON", "off", {}, {"yes": False}),
        (
            "media_player.a",
            "KIND_ON",
            "playing",
            {"media_title": "A song"},
            {"yes": True},
        ),
        ("media_player.a", "KIND_ON", "standby", {}, {"yes": False}),
        ("climate.a", "KIND_HVAC", "heat", {"hvac_action": "idle"}, {"word": "idle"}),
        ("climate.a", "KIND_HVAC", "heat_cool", {}, {"word": "heat_cool"}),
        (
            "sensor.a",
            "KIND_TEMPERATURE",
            "0",
            {"unit_of_measurement": "°C"},
            {"number": 0, "unit": "UNIT_CELSIUS"},
        ),
        (
            "sensor.a",
            "KIND_TEMPERATURE",
            "300",
            {"unit_of_measurement": "K"},
            {"number": 26.85, "unit": "UNIT_CELSIUS"},
        ),
        (
            "sensor.a",
            "KIND_POWER",
            "1.5",
            {"unit_of_measurement": "kW"},
            {"number": 1500, "unit": "UNIT_WATT"},
        ),
        (
            "sensor.a",
            "KIND_POWER",
            "1.5",
            {"unit_of_measurement": "bananas"},
            {"missing": "MISSING_UNKNOWN"},
        ),
        ("sensor.a", "KIND_POWER", "1.5", {}, {"missing": "MISSING_UNKNOWN"}),
        ("sensor.a", "KIND_HUMIDITY", "nan", {}, {"missing": "MISSING_UNKNOWN"}),
        ("sensor.a", "KIND_HUMIDITY", "wet", {}, {"missing": "MISSING_UNKNOWN"}),
    ],
)
def test_value(
    entity_id: str, kind: str, state: str, attributes: dict, expected: dict
) -> None:
    """Every state says one thing, and unknown is never off."""
    now = value(entity_id, kind, State(entity_id, state, attributes))
    assert now.pop("at").endswith("Z")
    assert now == {"id": f"entity_id:{entity_id}", "kind": kind} | expected


def test_no_state() -> None:
    """An entity whose integration is not loaded is unavailable."""
    assert value("lock.a", "KIND_LOCKED", None)["missing"] == "MISSING_UNAVAILABLE"
