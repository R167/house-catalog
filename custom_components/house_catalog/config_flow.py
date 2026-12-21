"""Connecting: approve in the browser or type a code, then choose rooms."""

from collections.abc import Mapping
import hashlib
from typing import Any

from homeassistant.config_entries import (
    SOURCE_REAUTH,
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import area_registry as ar, instance_id
from homeassistant.helpers.config_entry_oauth2_flow import (
    LocalOAuth2ImplementationWithPkce,
)
from homeassistant.helpers.selector import (
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
)
from homeassistant.loader import async_get_integration
import voluptuous as vol

from .api import CatalogError, call
from .const import (
    ADDRESS,
    CONF_HOUSE,
    CONF_KEY,
    CONF_ROOMS,
    CONF_SOURCE,
    DOMAIN,
    NO_AREA,
)
from .shared import rooms

APP = "home-assistant"
# The catalog's error codes that have a text of their own.
ERRORS = {
    "not_found": "wrong_code",
    "invalid_argument": "wrong_code",
    "failed_precondition": "other_source",
    "resource_exhausted": "too_many",
    "unimplemented": "too_old",
}


def _rooms_schema(hass: HomeAssistant, chosen: list[str] | None = None) -> vol.Schema:
    """Return the list of rooms. At first all are ticked but "No area"."""
    areas = {area.id: area.name for area in ar.async_get(hass).async_list_areas()}
    counts = rooms(hass)
    names = dict(sorted(areas.items(), key=lambda area: area[1].casefold()))
    names[NO_AREA] = "No area"
    offered = [room for room in names if room in counts or room in (chosen or [])]
    if chosen is None:
        chosen = [room for room in offered if room != NO_AREA]
    options = []
    for room in offered:
        count = counts.get(room, 0)
        devices = "1 device" if count == 1 else f"{count} devices"
        options.append(SelectOptionDict(value=room, label=f"{names[room]} ({devices})"))
    ticked = [room for room in offered if room in chosen]
    return vol.Schema(
        {
            vol.Required(CONF_ROOMS, default=ticked): SelectSelector(
                SelectSelectorConfig(
                    options=options, multiple=True, mode=SelectSelectorMode.LIST
                )
            )
        }
    )


class HouseCatalogConfigFlow(ConfigFlow, domain=DOMAIN):
    """Connect this Home Assistant to a house in the catalog."""

    _oauth: LocalOAuth2ImplementationWithPkce
    _approval: dict[str, Any]
    _connected: dict[str, Any]

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlowWithReload:
        """Return the form to change rooms."""
        return HouseCatalogOptionsFlow()

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask which way to connect."""
        return await self._async_ways("user")

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Connect again, after the key was replaced or the source removed."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask which way to connect again."""
        return await self._async_ways("reauth_confirm")

    async def _async_ways(self, step_id: str) -> ConfigFlowResult:
        # The browser comes back through My Home Assistant, the only return
        # address that the catalog takes.
        if "my" not in self.hass.config.components:
            return await self.async_step_code()
        return self.async_show_menu(step_id=step_id, menu_options=["approve", "code"])

    async def async_step_approve(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Open the catalog's approve page, and wait for the browser to return."""
        if user_input is None:
            # Home Assistant's helper signs the state, which names this flow, and
            # its callback view checks it.
            self._oauth = LocalOAuth2ImplementationWithPkce(
                self.hass, DOMAIN, APP, f"{ADDRESS}/approve", ""
            )
            url = await self._oauth.async_generate_authorize_url(self.flow_id)
            return self.async_external_step(step_id="approve", url=url)
        self._approval = user_input
        return self.async_external_step_done(next_step_id="approved")

    async def async_step_approved(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Use what the browser brought back."""
        if "code" not in self._approval:
            return self.async_abort(reason="not_approved")
        code, verifier = self._approval["code"], self._oauth.code_verifier
        if error := await self._async_exchange(code, verifier):
            return self.async_abort(reason=error)
        return await self._async_exchanged()

    async def async_step_code(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for a code from the catalog."""
        errors = {}
        if user_input is not None:
            error = await self._async_exchange(user_input["code"])
            if not error:
                return await self._async_exchanged()
            errors["code"] = error
        return self.async_show_form(
            step_id="code",
            data_schema=vol.Schema({vol.Required("code"): str}),
            errors=errors,
        )

    async def _async_exchange(self, code: str, verifier: str = "") -> str | None:
        """Exchange a code for the key, or return which error to show."""
        instance = await instance_id.async_get(self.hass)
        integration = await async_get_integration(self.hass, DOMAIN)
        body = {
            "code": code,
            "codeVerifier": verifier,
            "app": APP,
            "appVersion": str(integration.version),
            # A hash, so that the installation's own ID stays here.
            "instance": hashlib.sha256(f"{DOMAIN}:{instance}".encode()).hexdigest()[
                :32
            ],
        }
        if self.source == SOURCE_REAUTH:
            body["sourceId"] = self._get_reauth_entry().data[CONF_SOURCE]
        try:
            self._connected = await call(self.hass, "Exchange", body)
        except CatalogError as err:
            return ERRORS.get(err.code, "cannot_connect")
        return None

    async def _async_exchanged(self) -> ConfigFlowResult:
        if self.source == SOURCE_REAUTH:
            return self.async_update_reload_and_abort(
                self._get_reauth_entry(), data=self._data()
            )
        return await self.async_step_rooms()

    def _data(self) -> dict[str, str]:
        return {
            CONF_KEY: self._connected["key"],
            CONF_SOURCE: self._connected["sourceId"],
            CONF_HOUSE: self._connected["houseName"],
        }

    async def async_step_rooms(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask which rooms to share. Nothing of the house is sent before."""
        data = self._data()
        if user_input is not None:
            return self.async_create_entry(
                title=data[CONF_HOUSE], data=data, options=user_input
            )
        return self.async_show_form(
            step_id="rooms",
            data_schema=_rooms_schema(self.hass),
            description_placeholders={"house": data[CONF_HOUSE]},
        )


class HouseCatalogOptionsFlow(OptionsFlowWithReload):
    """Change the rooms."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask which rooms to share."""
        if user_input is not None:
            return self.async_create_entry(data=user_input)
        return self.async_show_form(
            step_id="init",
            data_schema=_rooms_schema(self.hass, self.config_entry.options[CONF_ROOMS]),
            description_placeholders={"house": self.config_entry.data[CONF_HOUSE]},
        )
