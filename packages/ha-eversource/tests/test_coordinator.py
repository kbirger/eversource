"""Tests for the coordinator, the failure handling, and the repair issues."""

from dataclasses import replace
from datetime import UTC, date, datetime

import pytest
from conftest import FakeClient, make_entry, sensor_id, setup_entry
from freezegun.api import FrozenDateTimeFactory
from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir

from custom_components.eversource.const import DOMAIN
from eversource_api import ApiError, CredentialsRejectedError, MfaRequiredError

NOW = "2026-12-25 17:00:00+00:00"
YESTERDAY = datetime(2026, 12, 24, tzinfo=UTC)


@pytest.fixture(autouse=True)
def today(freezer: FrozenDateTimeFactory) -> FrozenDateTimeFactory:
    freezer.move_to(NOW)
    return freezer


def reauth_flows(hass: HomeAssistant) -> list:
    return [
        f
        for f in hass.config_entries.flow.async_progress_by_handler(DOMAIN)
        if f["context"]["source"] == SOURCE_REAUTH
    ]


async def refresh(hass: HomeAssistant, entry) -> None:
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()


async def test_an_api_error_keeps_the_values_and_marks_them_stale(
    hass: HomeAssistant, fake_client: FakeClient
) -> None:
    entry = await setup_entry(hass, make_entry(hass))
    total = sensor_id(hass, "total_rate")
    assert hass.states.get(total).attributes["stale"] is False
    fake_client.errors["get_usage"] = [ApiError(503, "/usage")]
    await refresh(hass, entry)
    state = hass.states.get(total)
    assert (state.state, state.attributes["stale"]) == ("0.42625", True)
    await refresh(hass, entry)
    assert hass.states.get(total).attributes["stale"] is False


async def test_a_missing_rate_class_keeps_the_values_and_marks_them_stale(
    hass: HomeAssistant, fake_client: FakeClient
) -> None:
    entry = await setup_entry(hass, make_entry(hass))
    supply = sensor_id(hass, "supply_rate")
    good = fake_client.schedules
    fake_client.schedules = [replace(s, rate_classes=("X9",)) for s in good]
    await refresh(hass, entry)
    state = hass.states.get(supply)
    assert (state.state, state.attributes["stale"]) == ("0.2399", True)
    assert entry.state is ConfigEntryState.LOADED
    fake_client.schedules = good
    await refresh(hass, entry)
    assert hass.states.get(supply).attributes["stale"] is False


async def test_stale_library_data_is_marked_stale(
    hass: HomeAssistant, fake_client: FakeClient
) -> None:
    fake_client.usage = replace(fake_client.usage, stale_since=YESTERDAY)
    await setup_entry(hass, make_entry(hass))
    assert hass.states.get(sensor_id(hass, "supply_rate")).attributes["stale"] is True


async def test_a_rejection_hidden_by_old_data_starts_one_reauth_flow(
    hass: HomeAssistant, fake_client: FakeClient
) -> None:
    entry = await setup_entry(hass, make_entry(hass))
    fake_client.sign_in_rejection = CredentialsRejectedError("rejected")
    fake_client.usage = replace(fake_client.usage, stale_since=YESTERDAY)
    await refresh(hass, entry)
    await refresh(hass, entry)
    assert len(reauth_flows(hass)) == 1
    assert entry.state is ConfigEntryState.LOADED
    assert hass.states.get(sensor_id(hass, "total_rate")).state == "0.42625"


async def test_a_rejection_error_starts_reauth_and_keeps_the_values(
    hass: HomeAssistant, fake_client: FakeClient
) -> None:
    entry = await setup_entry(hass, make_entry(hass))
    fake_client.errors["get_accounts"] = [CredentialsRejectedError("rejected")]
    await refresh(hass, entry)
    assert len(reauth_flows(hass)) == 1
    assert hass.states.get(sensor_id(hass, "total_rate")).state == "0.42625"


@pytest.mark.parametrize("hidden", [False, True])
async def test_a_second_factor_creates_an_issue_and_no_reauth(
    hass: HomeAssistant, fake_client: FakeClient, hidden: bool
) -> None:
    entry = await setup_entry(hass, make_entry(hass))
    issue_id = f"mfa_required_{entry.entry_id}"
    registry = ir.async_get(hass)
    assert registry.async_get_issue(DOMAIN, issue_id) is None
    if hidden:
        fake_client.sign_in_rejection = MfaRequiredError("mfa")
    else:
        fake_client.errors["get_accounts"] = [MfaRequiredError("mfa")]
    await refresh(hass, entry)
    assert registry.async_get_issue(DOMAIN, issue_id) is not None
    assert reauth_flows(hass) == []
    assert hass.states.get(sensor_id(hass, "total_rate")).state == "0.42625"
    fake_client.sign_in_rejection = None
    await refresh(hass, entry)
    assert registry.async_get_issue(DOMAIN, issue_id) is None


async def test_ended_delivery_rates_create_an_issue_until_new_rates_arrive(
    hass: HomeAssistant, fake_client: FakeClient, today: FrozenDateTimeFactory
) -> None:
    entry = await setup_entry(hass, make_entry(hass))
    issue_id = f"delivery_rates_ended_{entry.entry_id}"
    registry = ir.async_get(hass)
    assert registry.async_get_issue(DOMAIN, issue_id) is None
    today.move_to("2027-01-02 17:00:00+00:00")
    await refresh(hass, entry)
    issue = registry.async_get_issue(DOMAIN, issue_id)
    assert issue is not None
    assert issue.translation_placeholders == {"rate_class": "R1", "end": "2026-12-31"}
    assert hass.states.get(sensor_id(hass, "delivery_rate")).state == "0.18635"
    fake_client.schedules = [
        replace(s, effective_to=date(2027, 3, 31)) for s in fake_client.schedules
    ]
    await refresh(hass, entry)
    assert registry.async_get_issue(DOMAIN, issue_id) is None


async def test_first_setup_with_an_api_error_is_retried(
    hass: HomeAssistant, fake_client: FakeClient
) -> None:
    fake_client.errors["get_accounts"] = [ApiError(503, "/account")]
    entry = await setup_entry(hass, make_entry(hass))
    assert entry.state is ConfigEntryState.SETUP_RETRY


async def test_first_setup_with_rejected_credentials_starts_reauth(
    hass: HomeAssistant, fake_client: FakeClient
) -> None:
    fake_client.errors["get_accounts"] = [CredentialsRejectedError("rejected")]
    entry = await setup_entry(hass, make_entry(hass))
    assert entry.state is ConfigEntryState.SETUP_ERROR
    assert len(reauth_flows(hass)) == 1


async def test_a_missing_supply_rate_is_an_error_and_keeps_the_values(
    hass: HomeAssistant, fake_client: FakeClient
) -> None:
    entry = await setup_entry(hass, make_entry(hass))
    fake_client.usage = replace(fake_client.usage, supply_rate=None)
    await refresh(hass, entry)
    state = hass.states.get(sensor_id(hass, "supply_rate"))
    assert (state.state, state.attributes["stale"]) == ("0.2399", True)
