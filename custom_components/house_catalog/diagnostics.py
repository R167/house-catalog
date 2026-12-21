"""Diagnostics: counts and the last error. No key, names or values."""

from typing import Any

from homeassistant.core import HomeAssistant

from .const import (
    ADDRESS,
    COMMAND_KEYS,
    CONF_ASSISTANTS,
    CONF_CONTROL,
    CONF_KEY,
    CONF_ROOMS,
)
from .sender import HouseCatalogEntry


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: HouseCatalogEntry
) -> dict[str, Any]:
    """Return what helps to find out why nothing arrives."""
    out: dict[str, Any] = {
        "address": ADDRESS,
        "has_key": CONF_KEY in entry.data,
        "rooms": len(entry.options[CONF_ROOMS]),
        "control": len(entry.options.get(CONF_CONTROL, [])),
        "assistants": entry.options.get(CONF_ASSISTANTS, False),
        "command_keys": list(COMMAND_KEYS),
    }
    if sender := getattr(entry, "runtime_data", None):
        out |= {
            "last_sent": sender.last_sent and sender.last_sent.isoformat(),
            "last_error": sender.last_error,
            "connection_open": sender.connection.is_open,
            "no_connection": sender.no_connection,
            "paused": sender.paused,
            "devices": len(sender.shared.devices),
            "entities": len(sender.shared.kinds),
            "connected": len(sender.connected),
            "operable": len(sender.shared.operable),
        }
    return out
