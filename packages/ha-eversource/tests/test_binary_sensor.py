"""Tests for the stale sensor."""

from dataclasses import replace

import pytest
from conftest import FakeClient, make_entry, sensor_id, setup_entry
from freezegun.api import FrozenDateTimeFactory
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from eversource_api import ApiError

SENSOR_KEYS = (
    "supply_rate",
    "delivery_rate",
    "total_rate",
    "delivery_rates_end",
    "last_bill_amount",
    "last_bill_date",
)


@pytest.fixture(autouse=True)
def today(freezer: FrozenDateTimeFactory) -> None:
    freezer.move_to("2026-12-25 17:00:00+00:00")


def stale_id(hass: HomeAssistant) -> str:
    entity_id = er.async_get(hass).async_get_entity_id(
        "binary_sensor", "eversource", "51000000001_stale"
    )
    assert entity_id is not None
    return entity_id


def assert_stale(hass: HomeAssistant, expected: bool) -> None:
    """The stale sensor and the attribute of each sensor must agree."""
    assert hass.states.get(stale_id(hass)).state == ("on" if expected else "off")
    for key in SENSOR_KEYS:
        assert hass.states.get(sensor_id(hass, key)).attributes["stale"] is expected


async def test_the_stale_sensor_is_a_diagnostic_problem_sensor(
    hass: HomeAssistant, fake_client: FakeClient
) -> None:
    await setup_entry(hass, make_entry(hass))
    state = hass.states.get(stale_id(hass))
    assert state.attributes["device_class"] == "problem"
    assert state.name == "Eversource 51000000001 Stale data"
    registered = er.async_get(hass).async_get(stale_id(hass))
    assert registered.entity_category is EntityCategory.DIAGNOSTIC
    assert_stale(hass, False)


async def test_a_failed_update_turns_it_on_and_a_good_update_turns_it_off(
    hass: HomeAssistant, fake_client: FakeClient
) -> None:
    entry = await setup_entry(hass, make_entry(hass))
    fake_client.errors["get_usage"] = [ApiError(503, "/usage")]
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert_stale(hass, True)
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert_stale(hass, False)


async def test_old_cached_data_turns_it_on(hass: HomeAssistant, fake_client: FakeClient) -> None:
    fake_client.usage = replace(fake_client.usage, stale_since=dt_util.utcnow())
    await setup_entry(hass, make_entry(hass))
    assert_stale(hass, True)


async def test_ended_delivery_rates_turn_it_on(
    hass: HomeAssistant, fake_client: FakeClient, freezer: FrozenDateTimeFactory
) -> None:
    freezer.move_to("2027-01-02 17:00:00+00:00")
    await setup_entry(hass, make_entry(hass))
    assert_stale(hass, True)
