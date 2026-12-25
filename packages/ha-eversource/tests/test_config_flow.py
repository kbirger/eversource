"""Tests for the config flow."""

from dataclasses import replace
from typing import Any

import pytest
from conftest import FakeClient
from homeassistant import config_entries
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.eversource.const import DOMAIN
from eversource_api import (
    ApiError,
    CredentialsRejectedError,
    MfaRequiredError,
    ParseError,
)
from eversource_api.models import Town

pytestmark = pytest.mark.usefixtures("no_setup")

AREA = "Greater Boston, Cambridge and South Shore"
EXPECTED_DATA = {
    "username": "me@example.com",
    "password": "s3cret-pw",
    "account": 51000000001,
    "town_id": "id-ma",
    "town_name": "Boston, MA",
    "rate_class": "R1",
    "area": AREA,
}


async def start(hass: HomeAssistant) -> dict[str, Any]:
    return await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )


async def sign_in(hass: HomeAssistant, flow_id: str) -> dict[str, Any]:
    return await hass.config_entries.flow.async_configure(
        flow_id, {"username": "me@example.com", "password": "s3cret-pw"}
    )


async def open_reconfigure(
    hass: HomeAssistant, config: MockConfigEntry, step: str
) -> dict[str, Any]:
    result = await config.start_reconfigure_flow(hass)
    return await hass.config_entries.flow.async_configure(
        result["flow_id"], {"next_step_id": step}
    )


async def finish_from_town_search(hass: HomeAssistant, flow_id: str) -> dict[str, Any]:
    """Walk from the town search to the end. The fake gives one town."""
    result = await hass.config_entries.flow.async_configure(flow_id, {"search": "Boston"})
    assert result["step_id"] == "rate_class"
    result = await hass.config_entries.flow.async_configure(flow_id, {"rate_class": "R1"})
    assert result["step_id"] == "area"
    result = await hass.config_entries.flow.async_configure(flow_id, {"area": AREA})
    assert result["type"] is FlowResultType.MENU
    assert result["step_id"] == "result"
    return await hass.config_entries.flow.async_configure(
        flow_id, {"next_step_id": "finish"}
    )


async def test_full_path_creates_the_entry(hass: HomeAssistant, fake_client: FakeClient) -> None:
    result = await start(hass)
    assert result["step_id"] == "user"
    result = await sign_in(hass, result["flow_id"])
    # One electric account and one town: the account and town steps are skipped.
    assert result["step_id"] == "town_search"
    result = await finish_from_town_search(hass, result["flow_id"])
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == EXPECTED_DATA
    assert result["result"].unique_id == "51000000001"
    assert result["title"] == "Eversource 51000000001"


async def test_the_result_menu_shows_the_bill_comparison(
    hass: HomeAssistant, fake_client: FakeClient
) -> None:
    result = await sign_in(hass, (await start(hass))["flow_id"])
    flow_id = result["flow_id"]
    await hass.config_entries.flow.async_configure(flow_id, {"search": "Boston"})
    await hass.config_entries.flow.async_configure(flow_id, {"rate_class": "R1"})
    result = await hass.config_entries.flow.async_configure(flow_id, {"area": AREA})
    placeholders = result["description_placeholders"]
    assert set(placeholders) == {"expected", "actual", "difference", "start", "end"}
    assert (placeholders["start"], placeholders["end"]) == ("2026-11-15", "2026-12-15")
    assert placeholders["actual"] == "180.50"
    assert result["menu_options"] == ["finish", "rate_class"]


async def test_without_a_bill_the_result_is_a_separate_menu(
    hass: HomeAssistant, fake_client: FakeClient
) -> None:
    fake_client.usage = replace(fake_client.usage, periods=())
    result = await sign_in(hass, (await start(hass))["flow_id"])
    flow_id = result["flow_id"]
    await hass.config_entries.flow.async_configure(flow_id, {"search": "Boston"})
    await hass.config_entries.flow.async_configure(flow_id, {"rate_class": "R1"})
    result = await hass.config_entries.flow.async_configure(flow_id, {"area": AREA})
    assert result["step_id"] == "result_no_bill"
    result = await hass.config_entries.flow.async_configure(
        flow_id, {"next_step_id": "finish"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_no_sign_in_form_asks_for_the_secret(
    hass: HomeAssistant, fake_client: FakeClient
) -> None:
    """A browser fills a saved password into a second secret field, which blocks the sign-in."""
    config = entry(hass)
    result = await start(hass)
    assert {str(k) for k in result["data_schema"].schema} == {"username", "password"}
    result = await config.start_reauth_flow(hass)
    assert {str(k) for k in result["data_schema"].schema} == {"password"}
    result = await open_reconfigure(hass, config, "credentials")
    assert {str(k) for k in result["data_schema"].schema} == {"password"}


async def test_the_secret_has_its_own_page_and_is_stored_clean(
    hass: HomeAssistant, fake_client: FakeClient
) -> None:
    config = entry(hass)
    result = await open_reconfigure(hass, config, "authenticator")
    assert {str(k) for k in result["data_schema"].schema} == {"totp_secret"}
    for bad in ("not base32!", "  ", ""):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"totp_secret": bad}
        )
        assert result["errors"] == {"base": "invalid_totp_secret"}
    assert config.data["totp_secret"] == "JBSWY3DPEHPK3PXP"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"totp_secret": "mfrg-gzdf mztw q2lk"}
    )
    assert result["reason"] == "reconfigure_successful"
    assert config.data["totp_secret"] == "MFRGGZDFMZTWQ2LK"
    assert config.data["password"] == "s3cret-pw"
    assert fake_client.calls == []


@pytest.mark.parametrize(
    ("error", "key"),
    [
        (CredentialsRejectedError("no"), "invalid_auth"),
        (MfaRequiredError("mfa"), "mfa_required"),
        (ParseError("page"), "cannot_read"),
        (ApiError(503, "/x"), "cannot_connect"),
    ],
)
async def test_sign_in_errors_show_their_key_and_the_flow_recovers(
    hass: HomeAssistant, fake_client: FakeClient, error: Exception, key: str
) -> None:
    fake_client.errors["get_accounts"] = [error]
    result = await sign_in(hass, (await start(hass))["flow_id"])
    assert result["step_id"] == "user"
    assert result["errors"] == {"base": key}
    result = await sign_in(hass, result["flow_id"])
    assert result["step_id"] == "town_search"
    result = await finish_from_town_search(hass, result["flow_id"])
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_a_usage_error_shows_its_key_and_the_flow_recovers(
    hass: HomeAssistant, fake_client: FakeClient
) -> None:
    fake_client.errors["get_usage"] = [ApiError(503, "/usage")]
    result = await sign_in(hass, (await start(hass))["flow_id"])
    assert result["errors"] == {"base": "cannot_connect"}
    result = await sign_in(hass, result["flow_id"])
    assert result["step_id"] == "town_search"


async def test_town_errors_and_no_towns_recover(
    hass: HomeAssistant, fake_client: FakeClient
) -> None:
    result = await sign_in(hass, (await start(hass))["flow_id"])
    flow_id = result["flow_id"]
    fake_client.towns = []
    result = await hass.config_entries.flow.async_configure(flow_id, {"search": "Nowhere"})
    assert result["errors"] == {"base": "no_towns"}
    fake_client.errors["find_towns"] = [ApiError(0, "/towns")]
    result = await hass.config_entries.flow.async_configure(flow_id, {"search": "Boston"})
    assert result["errors"] == {"base": "cannot_connect"}
    fake_client.towns = [Town("id-ma", "Boston, MA")]
    fake_client.errors["get_delivery_schedules"] = [ParseError("no tables")]
    result = await hass.config_entries.flow.async_configure(flow_id, {"search": "Boston"})
    assert result["errors"] == {"base": "cannot_read"}
    result = await finish_from_town_search(hass, flow_id)
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_several_towns_and_several_accounts_show_their_steps(
    hass: HomeAssistant, fake_client: FakeClient
) -> None:
    second = replace(fake_client.accounts[1], billing_account=51000000009)
    fake_client.accounts = [*fake_client.accounts, second]
    fake_client.towns = [Town("id-ma", "Boston, MA"), Town("id-ma2", "Boston, MA 02")]
    result = await sign_in(hass, (await start(hass))["flow_id"])
    assert result["step_id"] == "account"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"account": "51000000009"}
    )
    assert result["step_id"] == "town_search"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"search": "Boston"}
    )
    assert result["step_id"] == "town"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"town": "id-ma2"}
    )
    assert result["step_id"] == "rate_class"
    # The gas account is not offered.
    assert [a.service_type.value for a in fake_client.accounts].count("gas") == 1


async def test_a_schedule_without_areas_skips_the_area_step(
    hass: HomeAssistant, fake_client: FakeClient
) -> None:
    schedules = [
        replace(
            s,
            components=tuple(
                replace(c, area=None) for c in s.components if c.area in (None, AREA)
            ),
        )
        for s in fake_client.schedules
    ]
    fake_client.schedules = schedules
    result = await sign_in(hass, (await start(hass))["flow_id"])
    flow_id = result["flow_id"]
    await hass.config_entries.flow.async_configure(flow_id, {"search": "Boston"})
    result = await hass.config_entries.flow.async_configure(flow_id, {"rate_class": "R1"})
    assert result["step_id"] == "result"
    result = await hass.config_entries.flow.async_configure(
        flow_id, {"next_step_id": "finish"}
    )
    assert result["data"]["area"] is None


async def test_the_login_needs_an_open_electric_account(
    hass: HomeAssistant, fake_client: FakeClient
) -> None:
    fake_client.accounts = [a for a in fake_client.accounts if a.service_type.value == "gas"]
    result = await sign_in(hass, (await start(hass))["flow_id"])
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "no_electric_account"


async def test_an_account_without_a_supply_rate_aborts(
    hass: HomeAssistant, fake_client: FakeClient
) -> None:
    fake_client.usage = replace(fake_client.usage, supply_rate=None)
    result = await sign_in(hass, (await start(hass))["flow_id"])
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "no_supply_rate"


async def test_the_same_account_cannot_be_added_twice(
    hass: HomeAssistant, fake_client: FakeClient
) -> None:
    MockConfigEntry(domain=DOMAIN, unique_id="51000000001", data=EXPECTED_DATA).add_to_hass(hass)
    result = await sign_in(hass, (await start(hass))["flow_id"])
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_the_result_menu_can_return_to_the_rate_class(
    hass: HomeAssistant, fake_client: FakeClient
) -> None:
    result = await sign_in(hass, (await start(hass))["flow_id"])
    flow_id = result["flow_id"]
    await hass.config_entries.flow.async_configure(flow_id, {"search": "Boston"})
    await hass.config_entries.flow.async_configure(flow_id, {"rate_class": "R1"})
    result = await hass.config_entries.flow.async_configure(flow_id, {"area": AREA})
    result = await hass.config_entries.flow.async_configure(
        flow_id, {"next_step_id": "rate_class"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "rate_class"
    result = await hass.config_entries.flow.async_configure(flow_id, {"rate_class": "R3"})
    assert result["step_id"] == "area"
    result = await hass.config_entries.flow.async_configure(flow_id, {"area": AREA})
    result = await hass.config_entries.flow.async_configure(
        flow_id, {"next_step_id": "finish"}
    )
    assert result["data"]["rate_class"] == "R3"


def entry(hass: HomeAssistant, **changes: Any) -> MockConfigEntry:
    config = MockConfigEntry(
        domain=DOMAIN,
        unique_id="51000000001",
        title="Eversource 51000000001",
        data=EXPECTED_DATA | {"totp_secret": "JBSWY3DPEHPK3PXP"} | changes,
    )
    config.add_to_hass(hass)
    return config


async def test_reauth_updates_the_password_and_keeps_the_secret(
    hass: HomeAssistant, fake_client: FakeClient
) -> None:
    config = entry(hass)
    result = await config.start_reauth_flow(hass)
    assert result["step_id"] == "reauth_confirm"
    assert result["description_placeholders"]["username"] == "me@example.com"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"password": "new-pw"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert config.data["password"] == "new-pw"
    assert config.data["totp_secret"] == "JBSWY3DPEHPK3PXP"


async def test_reauth_with_a_wrong_password_shows_the_error_and_recovers(
    hass: HomeAssistant, fake_client: FakeClient
) -> None:
    config = entry(hass)
    fake_client.errors["get_accounts"] = [CredentialsRejectedError("no")]
    result = await config.start_reauth_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"password": "bad"}
    )
    assert result["errors"] == {"base": "invalid_auth"}
    assert config.data["password"] == "s3cret-pw"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"password": "good"}
    )
    assert result["reason"] == "reauth_successful"
    assert config.data["password"] == "good"


async def test_reauth_with_a_different_login_aborts(
    hass: HomeAssistant, fake_client: FakeClient
) -> None:
    config = entry(hass, account=51999999999)
    result = await config.start_reauth_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"password": "new-pw"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "wrong_account"
    assert config.data["password"] == "s3cret-pw"


async def test_reconfigure_changes_the_rate_class_of_the_entry(
    hass: HomeAssistant, fake_client: FakeClient
) -> None:
    config = entry(hass)
    result = await config.start_reconfigure_flow(hass)
    assert result["type"] is FlowResultType.MENU
    assert result["menu_options"] == ["credentials", "authenticator", "town_search"]
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"next_step_id": "town_search"}
    )
    flow_id = result["flow_id"]
    result = await hass.config_entries.flow.async_configure(flow_id, {"search": "Boston"})
    assert result["step_id"] == "rate_class"
    result = await hass.config_entries.flow.async_configure(flow_id, {"rate_class": "R3"})
    result = await hass.config_entries.flow.async_configure(flow_id, {"area": AREA})
    assert result["step_id"] == "result"
    result = await hass.config_entries.flow.async_configure(
        flow_id, {"next_step_id": "finish"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert config.data["rate_class"] == "R3"
    assert config.data["password"] == "s3cret-pw"
    assert len(hass.config_entries.async_entries(DOMAIN)) == 1


async def test_reconfigure_credentials_uses_the_same_checks(
    hass: HomeAssistant, fake_client: FakeClient
) -> None:
    config = entry(hass)
    result = await config.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"next_step_id": "credentials"}
    )
    assert result["step_id"] == "credentials"
    fake_client.errors["get_accounts"] = [CredentialsRejectedError("no")]
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"password": "bad"}
    )
    assert result["errors"] == {"base": "invalid_auth"}
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"password": "new-pw"}
    )
    assert result["reason"] == "reconfigure_successful"
    assert (config.data["password"], config.data["totp_secret"]) == (
        "new-pw",
        "JBSWY3DPEHPK3PXP",
    )


async def test_no_form_holds_the_stored_password_or_secret(
    hass: HomeAssistant, fake_client: FakeClient
) -> None:
    config = entry(hass)
    forms = []
    result = await config.start_reauth_flow(hass)
    forms.append(result)
    for step in ("credentials", "authenticator"):
        forms.append(await open_reconfigure(hass, config, step))
    for form in forms:
        assert form["type"] is FlowResultType.FORM
        text = repr(form["data_schema"].schema) + repr(form["data_schema"].schema.keys())
        for key in form["data_schema"].schema:
            text += repr(getattr(key, "default", "")) + repr(getattr(key, "description", ""))
        assert "s3cret-pw" not in text
        assert "JBSWY3DPEHPK3PXP" not in text
    assert config.state is ConfigEntryState.NOT_LOADED
