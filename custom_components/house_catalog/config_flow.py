"""Connecting: approve in the browser or type a code, then choose rooms."""

from collections.abc import Mapping
import hashlib
import re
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
    AUTH_CALLBACK_PATH,
    HEADER_FRONTEND_BASE,
    LocalOAuth2ImplementationWithPkce,
)
from homeassistant.helpers.http import current_request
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
# This Home Assistant's own address, where the public internet can't reach it. The
# catalog takes no other without asking: it is the pattern of protocol/returns.json.
OCTET = "(25[0-5]|2[0-4][0-9]|1[0-9][0-9]|[1-9]?[0-9])"
OWN_RETURN = re.compile(
    "^https?://("
    f"(10|127)([.]{OCTET}){{3}}"
    "|(192[.]168|169[.]254|172[.](1[6-9]|2[0-9]|3[01])"
    f"|100[.](6[4-9]|[7-9][0-9]|1[01][0-9]|12[0-7]))([.]{OCTET}){{2}}"
    r"|\[(::1|(f[cd][0-9a-f]{2}|fe[89ab][0-9a-f]):[0-9a-f:]*)\]"
    "|[a-z][a-z0-9_-]*"
    "|([a-z0-9_-]+[.])+(local|lan|home[.]arpa|internal)"
    ")(:[0-9]{1,5})?/auth/external/callback$"
)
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


def _opened_at() -> str | None:
    """Return the callback at the address where the browser has Home Assistant open."""
    request = current_request.get()
    base = request.headers.get(HEADER_FRONTEND_BASE) if request else None
    return f"{base}{AUTH_CALLBACK_PATH}" if base else None


def _own_return() -> str | None:
    """Return where the browser can come straight back to, if the catalog takes it."""
    address = _opened_at()
    return address if address and OWN_RETURN.fullmatch(address) else None


class _Approval(LocalOAuth2ImplementationWithPkce):
    """Comes back through My Home Assistant only from where it has to."""

    @property
    def redirect_uri(self) -> str:
        """Return the address that the browser comes back to."""
        return _own_return() or super().redirect_uri

    @property
    def extra_authorize_data(self) -> dict:
        """Offer a public address too, which an admin can save in the catalog.

        A catalog that doesn't know it, or doesn't take it, uses redirect_uri.
        """
        data = super().extra_authorize_data
        address = _opened_at()
        if address and address.startswith("https://") and not _own_return():
            data = data | {"own_redirect_uri": address}
        return data


class HouseCatalogConfigFlow(ConfigFlow, domain=DOMAIN):
    """Connect this Home Assistant to a house in the catalog."""

    _oauth: _Approval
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
        # Without either, the browser has no way back that the catalog takes.
        if not _own_return() and "my" not in self.hass.config.components:
            return await self.async_step_code()
        return self.async_show_menu(step_id=step_id, menu_options=["approve", "code"])

    async def async_step_approve(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Open the catalog's approve page, and wait for the browser to return."""
        if user_input is None:
            # Home Assistant's helper signs the state, which names this flow, and
            # its callback view checks it.
            self._oauth = _Approval(self.hass, DOMAIN, APP, f"{ADDRESS}/approve", "")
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
