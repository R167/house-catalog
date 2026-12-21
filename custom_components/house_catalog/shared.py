"""What is shared: which entities, as what, and what they show now.

An entity is sent only if _kind knows it. That is the whole list: there is no
kind for people, phones, cameras, motion, alarms, calendars, lists or what is
playing.
"""

from collections.abc import Collection, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
import math
import re
from typing import Any

from homeassistant.const import (
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
    UnitOfPower,
    UnitOfTemperature,
)
from homeassistant.core import HomeAssistant, State
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import (
    area_registry as ar,
    device_registry as dr,
    entity_registry as er,
    floor_registry as fr,
)
from homeassistant.util.unit_conversion import PowerConverter, TemperatureConverter

from .const import NO_AREA

DOMAINS = {
    "light": "KIND_ON",
    "switch": "KIND_ON",
    "fan": "KIND_ON",
    "humidifier": "KIND_ON",
    "media_player": "KIND_ON",
    "lock": "KIND_LOCKED",
    "valve": "KIND_VALVE",
    "climate": "KIND_HVAC",
}
BINARY_SENSORS = {
    "door": "KIND_OPEN",
    "garage_door": "KIND_OPEN",
    "window": "KIND_OPEN",
    "opening": "KIND_OPEN",
    "lock": "KIND_LOCKED",
    "moisture": "KIND_WET",
}
SENSORS = {
    "temperature": "KIND_TEMPERATURE",
    "humidity": "KIND_HUMIDITY",
    "power": "KIND_POWER",
}
# All that the catalog can ever turn on and off, whatever is on the house's list.
OPERABLE = {"light", "switch"}
SHADES = {"awning", "blind", "curtain", "damper", "shade", "shutter"}

# These change all the time. All other kinds are states.
MEASURED = set(SENSORS.values())

# The states that are yes and no. Any other is sent as the word it is.
YES_NO = {
    "KIND_ON": ("on", "off"),
    "KIND_LOCKED": ("locked", "unlocked"),
    "KIND_OPEN": ("open", "closed"),
    "KIND_SHADE": ("open", "closed"),
    "KIND_VALVE": ("open", "closed"),
}


@dataclass
class Shared:
    """What the chosen rooms have."""

    # The protocol's Devices and Places.
    devices: list[dict[str, Any]] = field(default_factory=list)
    places: list[dict[str, Any]] = field(default_factory=list)
    # The kind of each shared entity.
    kinds: dict[str, str] = field(default_factory=dict)
    # The IDs by which the catalog may name each: its own, and its device's.
    ids: dict[str, set[str]] = field(default_factory=dict)
    # The entities that the catalog can turn on and off.
    operable: set[str] = field(default_factory=set)


def _kind(entry: er.RegistryEntry) -> str | None:
    """Return what an entity says, or None if it is not one to share."""
    device_class = entry.device_class or entry.original_device_class or ""
    if entry.domain == "binary_sensor":
        return BINARY_SENSORS.get(device_class)
    if entry.domain == "sensor":
        return SENSORS.get(device_class)
    if entry.domain == "cover":
        return "KIND_SHADE" if device_class in SHADES else "KIND_OPEN"
    return DOMAINS.get(entry.domain)


def _whole(hass: HomeAssistant, device_id: str | None) -> dr.DeviceEntry | None:
    """Return the device that an entity's device is, or is a part of."""
    registry = dr.async_get(hass)
    device = registry.async_get(device_id) if device_id else None
    if isinstance(device, dr.ChildDeviceEntry):
        return registry.async_get(device.parent_device_id, include_child_devices=False)
    return device


def _candidates(
    hass: HomeAssistant,
) -> Iterator[tuple[er.RegistryEntry, str, dr.DeviceEntry | None, str]]:
    """Yield what could be shared: entity, kind, device and room."""
    entries = sorted(er.async_get(hass).entities.values(), key=lambda e: e.entity_id)
    # Who tracks each device: the tracker's integration and config entry. A phone, a
    # car, a tag and a client of the router are tracked by who made the device. A
    # plug can have a tracker too, from a router integration that joined it.
    trackers: dict[str, set[str | None]] = {}
    for entry in entries:
        if entry.domain == "device_tracker" and (
            device := _whole(hass, entry.device_id)
        ):
            trackers.setdefault(device.id, set()).update(
                {entry.platform, entry.config_entry_id} - {None}
            )
    for entry in entries:
        if (
            (kind := _kind(entry)) is None
            or entry.disabled_by
            or entry.hidden_by
            or entry.entity_category
            or entry.platform in ("mobile_app", "group")
        ):
            continue
        device = _whole(hass, entry.device_id)
        if device and (
            device.entry_type is dr.DeviceEntryType.SERVICE
            # The device's owner counts as well, for a helper on a phone or a car.
            or {entry.platform, entry.config_entry_id, device.config_entry_id}
            & trackers.get(device.id, set())
        ):
            continue
        room = er.async_get_effective_area_id(hass, entry) or NO_AREA
        yield entry, kind, device, room


def rooms(hass: HomeAssistant) -> dict[str, int]:
    """Return how many devices each room could share."""
    found: dict[str, set[str]] = {}
    for entry, _, device, room in _candidates(hass):
        found.setdefault(room, set()).add(device.id if device else entry.entity_id)
    return {room: len(devices) for room, devices in found.items()}


def can_operate(hass: HomeAssistant, chosen: Collection[str]) -> dict[str, str]:
    """Return the lights and switches of the chosen rooms, with a name for each."""
    names = {}
    for entry, _, device, room in _candidates(hass):
        if room not in chosen or entry.domain not in OPERABLE:
            continue
        state = hass.states.get(entry.entity_id)
        name = state.name if state else entry.name or entry.original_name
        area = ar.async_get(hass).async_get_area(room)
        where = f", {area.name}" if area else ""
        names[entry.entity_id] = (
            f"{name or _name(device) or entry.entity_id}{where} ({entry.entity_id})"
        )
    return names


def shared(
    hass: HomeAssistant,
    chosen: Collection[str],
    control: Collection[str] = (),
    assistants: bool = False,
) -> Shared:
    """Return what the chosen rooms share, and what of it the catalog can operate."""
    out = Shared()
    devices: dict[str, dict[str, Any]] = {}
    places: dict[str, dict[str, Any]] = {}
    kinds: dict[str, set[str]] = {}

    for entry, kind, device, room in _candidates(hass):
        if room not in chosen:
            continue
        where = _place(hass, room, places)
        entity = f"entity_id:{entry.entity_id}"
        out.kinds[entry.entity_id] = kind
        out.ids[entry.entity_id] = ids = {entity}
        part = {"id": entity, "stableId": entry.id} | _said(
            name=entry.name or entry.original_name
        )
        if entry.domain in OPERABLE and entry.entity_id in control:
            out.operable.add(entry.entity_id)
            part["operable"] = {"onOff": True, "agents": assistants}
        if device is None:
            devices[entity] = part | _said(place=where)
        else:
            whole = f"device_id:{device.id}"
            ids.add(whole)
            if whole not in devices:
                # The device can be in a room that is not shared: then its name
                # is sent, as the entity's is, but not its room.
                home = dr.async_get_effective_area_id(hass, device)
                devices[whole] = _device(device) | _said(
                    place=_place(hass, home, places) if home in chosen else None
                )
            parts = devices[whole]["parts"]
            if entry.device_id and entry.device_id != device.id:
                child = f"device_id:{entry.device_id}"
                ids.add(child)
                if all(known["id"] != child for known in parts):
                    part_device = dr.async_get(hass).async_get(entry.device_id)
                    parts.append({"id": child} | _said(name=_name(part_device)))
            if where != devices[whole].get("place"):
                part |= _said(place=where)
            parts.append(part)
        # A sensor's kinds do not say what the device is.
        sensor = entry.domain in ("sensor", "binary_sensor")
        kinds.setdefault(whole if device else entity, set()).add("" if sensor else kind)

    for device_id, found in kinds.items():
        devices[device_id]["type"] = _type(found)
    out.devices, out.places = list(devices.values()), list(places.values())
    return out


def _place(
    hass: HomeAssistant, room: str | None, places: dict[str, dict[str, Any]]
) -> str | None:
    """Return a room's ID, and list the room and its floor."""
    if not room or not (area := ar.async_get(hass).async_get_area(room)):
        return None
    place = {"id": f"area_id:{area.id}", "type": "PLACE_TYPE_AREA"}
    if area.floor_id and (floor := fr.async_get(hass).async_get_floor(area.floor_id)):
        place["floor"] = f"floor_id:{floor.floor_id}"
        places[place["floor"]] = {
            "id": place["floor"],
            "type": "PLACE_TYPE_FLOOR",
        } | _said(name=floor.name)
        if floor.level is not None:
            places[place["floor"]]["level"] = floor.level
    places[place["id"]] = place | _said(name=area.name)
    return place["id"]


def _name(device: dr.AnyDeviceEntry | None) -> str | None:
    return device and (device.name_by_user or device.name)


def _device(device: dr.DeviceEntry) -> dict[str, Any]:
    macs = {
        dr.format_mac(address)
        for kind, address in device.connections
        if kind == dr.CONNECTION_NETWORK_MAC
    }
    return {
        "id": f"device_id:{device.id}",
        "macs": sorted(
            m for m in macs if re.fullmatch(r"([0-9a-f]{2}:){5}[0-9a-f]{2}", m)
        ),
        "parts": [],
    } | _said(
        name=_name(device),
        make=device.manufacturer,
        model=device.model,
        serial=device.serial_number,
    )


def _type(kinds: set[str]) -> str:
    """Return what a device is, by what of it is no sensor."""
    for kind, name in (("LOCKED", "LOCK"), ("HVAC", "THERMOSTAT"), ("SHADE", "SHADE")):
        if f"KIND_{kind}" in kinds:
            return f"DEVICE_TYPE_{name}"
    return "DEVICE_TYPE_SENSOR" if kinds == {""} else "DEVICE_TYPE_SMART_DEVICE"


def _said(**fields: str | None) -> dict[str, str]:
    """Return the fields that say something, in the form that is allowed."""
    return {
        name: re.sub(r"[\x00-\x1f\x7f-\x9f]", " ", str(text))[:200]
        for name, text in fields.items()
        if text
    }


def value(entity_id: str, kind: str, state: State | None) -> dict[str, Any]:
    """Return what an entity shows, as the protocol's Value."""
    out: dict[str, Any] = {"id": f"entity_id:{entity_id}", "kind": kind}
    if state is None:
        out["at"] = timestamp(datetime.now(UTC))
        return out | {"missing": "MISSING_UNAVAILABLE"}
    out["at"] = timestamp(
        state.last_reported if kind in MEASURED else state.last_updated
    )
    if state.state == STATE_UNAVAILABLE:
        return out | {"missing": "MISSING_UNAVAILABLE"}
    if state.state in (STATE_UNKNOWN, ""):
        return out | {"missing": "MISSING_UNKNOWN"}
    if kind in MEASURED:
        return out | _number(kind, state)
    if kind == "KIND_HVAC":
        return out | _word(state.attributes.get("hvac_action") or state.state)
    if state.domain == "binary_sensor":
        # "On" is open, wet, and for a lock unlocked.
        return out | {"yes": (state.state == "on") != (kind == "KIND_LOCKED")}
    if state.domain == "media_player":
        # Only that it is on: not whether it plays, or what.
        return out | {"yes": state.state not in ("off", "standby")}
    if state.domain == "lock" and state.state == "open":
        return out | {"yes": False}
    if state.state in YES_NO[kind]:
        return out | {"yes": state.state == YES_NO[kind][0]}
    return out | _word(state.state)


def _number(kind: str, state: State) -> dict[str, Any]:
    unit = state.attributes.get("unit_of_measurement")
    try:
        number = float(state.state)
        if kind == "KIND_POWER":
            number = PowerConverter.convert(number, unit, UnitOfPower.WATT)
            name = "UNIT_WATT"
        elif kind == "KIND_HUMIDITY":
            name = "UNIT_PERCENT"
        elif unit == UnitOfTemperature.FAHRENHEIT:
            name = "UNIT_FAHRENHEIT"
        else:
            number = TemperatureConverter.convert(
                number, unit, UnitOfTemperature.CELSIUS
            )
            name = "UNIT_CELSIUS"
    except ValueError, HomeAssistantError:
        return {"missing": "MISSING_UNKNOWN"}
    if not math.isfinite(number):
        return {"missing": "MISSING_UNKNOWN"}
    return {"number": round(number, 3), "unit": name}


def _word(text: str) -> dict[str, str]:
    return {"word": re.sub(r"[^a-z_]", "_", str(text).lower())[:32]}


def timestamp(at: datetime) -> str:
    """Return a time as the protocol has it."""
    at = at.astimezone(UTC)
    return at.isoformat(timespec="milliseconds").replace("+00:00", "Z")
