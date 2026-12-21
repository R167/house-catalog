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
    BooleanSelector,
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
    CONF_ASSISTANTS,
    CONF_CONTROL,
    CONF_HOUSE,
    CONF_KEY,
    CONF_ROOMS,
    CONF_SOURCE,
    DOMAIN,
    NO_AREA,
)
from .shared import OPERABLE, can_operate, rooms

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


class _Choices(SelectSelector):
    """A list that the options flow checks itself, so that it can say what is wrong."""

    def __call__(self, data: Any) -> list[str]:
        """Take any list of IDs."""
        return vol.Schema([str])(data)


def _rooms_field(
    hass: HomeAssistant, chosen: list[str] | None = None
) -> tuple[list[str], SelectSelectorConfig]:
    """Return the ticked rooms and the list. At first all are ticked but "No area"."""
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
    return [room for room in offered if room in chosen], SelectSelectorConfig(
        options=options, multiple=True, mode=SelectSelectorMode.LIST
    )


def _options_schema(hass: HomeAssistant, options: Mapping[str, Any]) -> vol.Schema:
    """Return the options as plain fields. One that is left out stays as it is."""
    ticked, offered_rooms = _rooms_field(hass, options[CONF_ROOMS])
    names = can_operate(hass, ticked)
    control = [i for i in options.get(CONF_CONTROL, []) if i in names]
    offered = SelectSelectorConfig(
        options=[
            SelectOptionDict(value=entity_id, label=name)
            for entity_id, name in sorted(
                names.items(), key=lambda item: item[1].casefold()
            )
        ],
        multiple=True,
        mode=SelectSelectorMode.DROPDOWN,
    )
    assistants = options.get(CONF_ASSISTANTS, False)
    return vol.Schema(
        {
            vol.Optional(CONF_ROOMS, default=ticked): _Choices(offered_rooms),
            vol.Optional(CONF_CONTROL, default=control): _Choices(offered),
            vol.Optional(CONF_ASSISTANTS, default=assistants): BooleanSelector(),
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
        """Return the form to change the options."""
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
        ticked, offered = _rooms_field(self.hass)
        return self.async_show_form(
            step_id="rooms",
            data_schema=vol.Schema(
                {vol.Required(CONF_ROOMS, default=ticked): SelectSelector(offered)}
            ),
            description_placeholders={"house": data[CONF_HOUSE]},
        )


class HouseCatalogOptionsFlow(OptionsFlowWithReload):
    """Change the rooms, and what the catalog can operate."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for all options in one form."""
        options = self.config_entry.options
        schema = _options_schema(self.hass, options)
        placeholders = {"house": self.config_entry.data[CONF_HOUSE], "wrong": ""}
        errors = {}
        if user_input is not None:
            errors, wrong = self._wrong(user_input)
            if not errors:
                operable = can_operate(self.hass, user_input[CONF_ROOMS])
                # What is not shared any more leaves the list, so that sharing it
                # again later does not let the catalog operate it.
                control = [i for i in operable if i in user_input[CONF_CONTROL]]
                return self.async_create_entry(
                    data=user_input | {CONF_CONTROL: control}
                )
            placeholders["wrong"] = ", ".join(wrong)
            schema = self.add_suggested_values_to_schema(schema, user_input)
        return self.async_show_form(
            step_id="init",
            data_schema=schema,
            errors=errors,
            description_placeholders=placeholders,
        )

    def _wrong(self, given: dict[str, Any]) -> tuple[dict[str, str], list[str]]:
        """Return the error of a field, and which of its values are wrong."""
        options = self.config_entry.options
        known = {area.id for area in ar.async_get(self.hass).async_list_areas()}
        known |= {NO_AREA, *options[CONF_ROOMS]}
        if wrong := [room for room in given[CONF_ROOMS] if room not in known]:
            return {CONF_ROOMS: "unknown_room"}, wrong
        control = given[CONF_CONTROL]
        if wrong := [i for i in control if i.partition(".")[0] not in OPERABLE]:
            return {CONF_CONTROL: "only_lights_and_switches"}, wrong
        # One that was on the list may just have left with its room.
        fine = {*can_operate(self.hass, given[CONF_ROOMS])}
        fine |= {*options.get(CONF_CONTROL, [])}
        if wrong := [i for i in control if i not in fine]:
            return {CONF_CONTROL: "not_in_shared_rooms"}, wrong
        return {}, []
