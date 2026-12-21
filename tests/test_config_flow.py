"""Connecting, choosing rooms, and connecting again."""

import json
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from homeassistant.config_entries import SOURCE_USER
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers.http import current_request
from homeassistant.setup import async_setup_component
from multidict import CIMultiDict
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.house_catalog.config_flow import OWN_RETURN
from custom_components.house_catalog.const import DOMAIN

from .conftest import House
from .receiver import Receiver


@pytest.fixture(autouse=True)
def my(hass: HomeAssistant) -> None:
    """Have My Home Assistant, as an installation has by default."""
    hass.config.components.add("my")


async def _way(hass: HomeAssistant, flow: dict, way: str) -> dict:
    assert flow["type"] is FlowResultType.MENU
    return await hass.config_entries.flow.async_configure(
        flow["flow_id"], {"next_step_id": way}
    )


async def _new(hass: HomeAssistant, way: str) -> dict:
    flow = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    return await _way(hass, flow, way)


async def test_code(hass: HomeAssistant, house: House, receiver: Receiver) -> None:
    """A wrong code is refused, a right one leads to the rooms."""
    flow = await _new(hass, "code")
    flow = await hass.config_entries.flow.async_configure(
        flow["flow_id"], {"code": "K7QM-4TXR-92HD"}
    )
    assert flow["errors"] == {"code": "wrong_code"}
    code = receiver.new_code()
    typed = f"{code[:4]}-{code[4:8]}-{code[8:]}".lower()
    flow = await hass.config_entries.flow.async_configure(
        flow["flow_id"], {"code": typed}
    )
    assert flow["step_id"] == "rooms"
    assert flow["description_placeholders"] == {"house": "Larkspur Lane"}
    (field,) = flow["data_schema"].schema
    assert field.default() == ["bedroom", "hall", "kitchen"]
    options = flow["data_schema"].schema[field].config["options"]
    assert [option["label"] for option in options] == [
        "Bedroom (1 device)",
        "Hall (2 devices)",
        "Kitchen (1 device)",
        "No area (1 device)",
    ]
    assert receiver.reports == []
    flow = await hass.config_entries.flow.async_configure(
        flow["flow_id"], {"rooms": ["hall"]}
    )
    assert flow["type"] is FlowResultType.CREATE_ENTRY
    assert flow["title"] == "Larkspur Lane"
    assert flow["options"] == {"rooms": ["hall"]}
    assert flow["data"]["key"] == receiver.key
    asked = receiver.exchanges[-1]
    assert len(asked["instance"]) == 32
    assert "sourceId" not in asked


async def test_approve(
    hass: HomeAssistant, house: House, receiver: Receiver, hass_client_no_auth
) -> None:
    """The browser goes to the catalog, and comes back with a code for this attempt."""
    assert await async_setup_component(hass, "auth", {})
    flow = await _new(hass, "approve")
    assert flow["type"] is FlowResultType.EXTERNAL_STEP
    query = parse_qs(urlsplit(flow["url"]).query)
    assert query["redirect_uri"] == ["https://my.home-assistant.io/redirect/oauth"]
    assert urlsplit(flow["url"]).path == "/approve"
    receiver.codes["approved-code"] = query["code_challenge"][0]

    browser = await hass_client_no_auth()
    wrong = await browser.get(
        "/auth/external/callback?code=approved-code&state=made-up"
    )
    assert wrong.status == 400
    answer = await browser.get(
        "/auth/external/callback",
        params={"code": "approved-code", "state": query["state"][0]},
    )
    assert answer.status == 200
    flow = await hass.config_entries.flow.async_configure(flow["flow_id"])
    assert flow["step_id"] == "rooms"
    assert receiver.exchanges[-1]["codeVerifier"]


def test_own_return() -> None:
    """The rule is the catalog's, so that it refuses no address that is sent."""
    rule = json.loads(
        (Path(__file__).parent.parent / "protocol/returns.json").read_text()
    )
    assert OWN_RETURN.pattern == rule["pattern"]
    assert [a for a in rule["accepted"] if not OWN_RETURN.fullmatch(a)] == []
    assert [a for a in rule["refused"] if OWN_RETURN.fullmatch(a)] == []


MY = "https://my.home-assistant.io/redirect/oauth"
LOCAL = "http://homeassistant.local:8123"
PUBLIC = "https://ha.example.com"


@pytest.mark.parametrize(
    ("my_loaded", "opened_at", "comes_back_to", "offers"),
    [
        (True, LOCAL, f"{LOCAL}/auth/external/callback", None),
        (False, LOCAL, f"{LOCAL}/auth/external/callback", None),
        (True, PUBLIC, MY, f"{PUBLIC}/auth/external/callback"),
        (True, "http://ha.example.com", MY, None),
        (True, None, MY, None),
        (False, PUBLIC, None, None),
    ],
)
async def test_return_address(
    hass: HomeAssistant,
    receiver: Receiver,
    my_loaded: bool,
    opened_at: str | None,
    comes_back_to: str | None,
    offers: str | None,
) -> None:
    """The browser comes straight back where it can. A code is always a way too."""
    if not my_loaded:
        hass.config.components.remove("my")

    class Request:
        headers = CIMultiDict({"HA-Frontend-Base": opened_at} if opened_at else {})

    token = current_request.set(Request())
    try:
        flow = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": SOURCE_USER}
        )
        if comes_back_to is None:
            assert flow["step_id"] == "code"
            return
        assert flow["menu_options"] == ["approve", "code"]
        flow = await _way(hass, flow, "approve")
    finally:
        current_request.reset(token)
    query = parse_qs(urlsplit(flow["url"]).query)
    assert query["redirect_uri"] == [comes_back_to]
    assert query.get("own_redirect_uri") == ([offers] if offers else None)
    assert query["code_challenge"]


async def test_not_approved(
    hass: HomeAssistant, receiver: Receiver, hass_client_no_auth
) -> None:
    """Somebody says no."""
    assert await async_setup_component(hass, "auth", {})
    flow = await _new(hass, "approve")
    state = parse_qs(urlsplit(flow["url"]).query)["state"][0]
    browser = await hass_client_no_auth()
    await browser.get(
        "/auth/external/callback", params={"error": "access_denied", "state": state}
    )
    flow = await hass.config_entries.flow.async_configure(flow["flow_id"])
    assert (flow["type"], flow["reason"]) == (FlowResultType.ABORT, "not_approved")


async def test_without_my(hass: HomeAssistant, receiver: Receiver) -> None:
    """Without My Home Assistant the browser could not come back."""
    hass.config.components.remove("my")
    flow = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert flow["step_id"] == "code"


@pytest.mark.parametrize(
    ("fail", "error"),
    [
        ("unavailable", "cannot_connect"),
        ("resource_exhausted", "too_many"),
        ("unimplemented", "too_old"),
    ],
)
async def test_errors(
    hass: HomeAssistant, receiver: Receiver, fail: str, error: str
) -> None:
    """Each error has its text."""
    receiver.fail = fail
    flow = await _new(hass, "code")
    flow = await hass.config_entries.flow.async_configure(
        flow["flow_id"], {"code": "K7QM-4TXR-92HD"}
    )
    assert flow["errors"] == {"code": error}


async def test_reauth(
    hass: HomeAssistant, entry: MockConfigEntry, receiver: Receiver
) -> None:
    """Connecting again keeps the rooms, and takes only the same source."""
    old = entry.data["key"]
    flow = await _way(hass, await entry.start_reauth_flow(hass), "code")
    code, receiver.source = receiver.new_code(), "another"
    flow = await hass.config_entries.flow.async_configure(
        flow["flow_id"], {"code": code}
    )
    assert flow["errors"] == {"code": "other_source"}
    receiver.source = "main-house-ha"
    flow = await hass.config_entries.flow.async_configure(
        flow["flow_id"], {"code": code}
    )
    assert flow["reason"] == "reauth_successful"
    assert entry.data["key"] == receiver.key != old
    assert entry.options["rooms"] == ["hall", "kitchen"]


async def _options(hass: HomeAssistant, entry: MockConfigEntry, *tries: dict) -> dict:
    """Answer the options form, each time in the same flow."""
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    for given in tries:
        flow = await hass.config_entries.options.async_configure(flow["flow_id"], given)
    await hass.async_block_till_done()
    return flow


async def test_options(
    hass: HomeAssistant, house: House, entry: MockConfigEntry, receiver: Receiver
) -> None:
    """Each field can be set by itself, and one that is left out stays."""
    house.entity("light.hall", "off", house.device("Hall lamp", "Hall"))
    house.entity("switch.fan", "off", house.device("Fan", "Kitchen"))
    assert await hass.config_entries.async_setup(entry.entry_id)
    form = await _options(hass, entry)
    fields = {str(key): key.default() for key in form["data_schema"].schema}
    assert fields == {"rooms": ["hall", "kitchen"], "control": [], "assistants": False}
    offered = form["data_schema"].schema["control"].config["options"]
    # No lock, and nothing of the rooms that are not shared.
    assert offered == [
        {"value": "switch.fan", "label": "fan, Kitchen (switch.fan)"},
        {"value": "light.hall", "label": "hall, Hall (light.hall)"},
    ]

    async def then(given: dict, **now: object) -> None:
        flow = await _options(hass, entry, given)
        assert flow["type"] is FlowResultType.CREATE_ENTRY
        assert entry.options == now

    both = ["hall", "kitchen"]
    await then({}, rooms=both, control=[], assistants=False)
    lamps = ["light.hall", "switch.fan"]
    await then({"control": lamps}, rooms=both, control=lamps, assistants=False)
    await then({"assistants": True}, rooms=both, control=lamps, assistants=True)
    # What leaves with its room does not come back with it, also if it is named.
    await then(
        {"rooms": ["hall"], "control": lamps},
        rooms=["hall"],
        control=["light.hall"],
        assistants=True,
    )
    await then({"rooms": both}, rooms=both, control=["light.hall"], assistants=True)
    await then(
        {"control": [], "assistants": False}, rooms=both, control=[], assistants=False
    )
    await then({"rooms": ["bedroom"]}, rooms=["bedroom"], control=[], assistants=False)


@pytest.mark.parametrize(
    ("given", "field", "error", "wrong"),
    [
        ({"rooms": ["hall", "attic"]}, "rooms", "unknown_room", "attic"),
        (
            {"control": ["light.bed", "light.made_up"]},
            "control",
            "not_in_shared_rooms",
            "light.bed, light.made_up",
        ),
        (
            {"control": ["lock.front_door"]},
            "control",
            "only_lights_and_switches",
            "lock.front_door",
        ),
        ({"control": ["Bed"]}, "control", "only_lights_and_switches", "Bed"),
    ],
)
async def test_options_errors(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    receiver: Receiver,
    given: dict,
    field: str,
    error: str,
    wrong: str,
) -> None:
    """It says which value is wrong, saves nothing, and takes a second try."""
    before = dict(entry.options)
    assert await hass.config_entries.async_setup(entry.entry_id)
    flow = await _options(hass, entry, given)
    assert flow["errors"] == {field: error}
    assert flow["description_placeholders"]["wrong"] == wrong
    assert entry.options == before
    flow = await _options(hass, entry, given, {"rooms": ["bedroom"], "control": []})
    assert flow["type"] is FlowResultType.CREATE_ENTRY
    # The light of a room that is chosen in the same answer.
    flow = await _options(hass, entry, {"rooms": ["bedroom"], "control": ["light.bed"]})
    assert entry.options["control"] == ["light.bed"]


async def test_options_api(
    hass: HomeAssistant, entry: MockConfigEntry, receiver: Receiver, hass_client
) -> None:
    """What an assistant sees and sends over Home Assistant's API."""
    assert await async_setup_component(hass, "config", {})
    assert await hass.config_entries.async_setup(entry.entry_id)
    browser = await hass_client()
    url = "/api/config/config_entries/options/flow"
    answer = await browser.post(url, json={"handler": entry.entry_id})
    form = await answer.json()
    assert [(f["name"], f.get("required", False)) for f in form["data_schema"]] == [
        ("rooms", False),
        ("control", False),
        ("assistants", False),
    ]
    assert "select" in form["data_schema"][1]["selector"]
    url = f"{url}/{form['flow_id']}"
    answer = await browser.post(url, json={"control": ["light.bed"]})
    assert (await answer.json())["errors"] == {"control": "not_in_shared_rooms"}
    answer = await browser.post(url, json={"control": "light.bed"})
    assert answer.status == 400
    given = {"rooms": ["bedroom"], "control": ["light.bed"], "assistants": True}
    answer = await browser.post(url, json=given)
    assert (await answer.json())["type"] == "create_entry"
    assert entry.options == given
