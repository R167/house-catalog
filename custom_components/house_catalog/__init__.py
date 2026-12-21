"""House Catalog: sends the devices of chosen rooms to a house catalog."""

import logging

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.start import async_at_started
from homeassistant.loader import async_get_integration

from .api import CatalogError, call
from .const import CONF_KEY, DOMAIN
from .sender import HouseCatalogEntry, Sender

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(hass: HomeAssistant, entry: HouseCatalogEntry) -> bool:
    """Start sending."""
    if CONF_KEY not in entry.data:
        raise ConfigEntryAuthFailed(
            translation_domain=DOMAIN, translation_key="not_connected"
        )
    integration = await async_get_integration(hass, DOMAIN)
    entry.runtime_data = Sender(hass, entry, str(integration.version))
    entry.async_on_unload(async_at_started(hass, entry.runtime_data.start))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: HouseCatalogEntry) -> bool:
    """Stop. Home Assistant ends the entry's task and listeners."""
    for issue in ("not_sending", "other_copy"):
        ir.async_delete_issue(hass, DOMAIN, issue)
    return True


async def async_remove_entry(hass: HomeAssistant, entry: HouseCatalogEntry) -> None:
    """Give up the key. It is deleted here whether or not that works."""
    if key := entry.data.get(CONF_KEY):
        try:
            await call(hass, "Disconnect", {}, key)
        except CatalogError as err:
            _LOGGER.warning("Could not tell the catalog of the removal: %s", err)
