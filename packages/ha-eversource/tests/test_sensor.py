"""Tests for the sensors."""

from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest
from conftest import FakeClient, make_entry, sensor_id, setup_entry
from freezegun.api import FrozenDateTimeFactory
from homeassistant.const import EVENT_STATE_CHANGED
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceEntryType

from custom_components.eversource.const import DOMAIN


@pytest.fixture(autouse=True)
def today(freezer: FrozenDateTimeFactory) -> None:
    freezer.move_to("2026-12-25 17:00:00+00:00")


async def test_the_states_come_from_the_fixtures(
    hass: HomeAssistant, fake_client: FakeClient
) -> None:
    await setup_entry(hass, make_entry(hass))
    assert hass.states.get(sensor_id(hass, "supply_rate")).state == "0.2399"
    assert hass.states.get(sensor_id(hass, "delivery_rate")).state == "0.18635"
    assert hass.states.get(sensor_id(hass, "total_rate")).state == "0.42625"
    assert hass.states.get(sensor_id(hass, "delivery_rates_end")).state == "2026-12-31"


async def test_the_rate_sensors_have_units_and_state_class(
    hass: HomeAssistant, fake_client: FakeClient
) -> None:
    await setup_entry(hass, make_entry(hass))
    state = hass.states.get(sensor_id(hass, "supply_rate"))
    assert state.attributes["unit_of_measurement"] == "USD/kWh"
    assert state.attributes["state_class"] == "measurement"
    assert state.attributes["stale"] is False
    end = hass.states.get(sensor_id(hass, "delivery_rates_end"))
    assert end.attributes["device_class"] == "date"
    assert end.attributes["stale"] is False


async def test_one_service_device_with_stable_unique_ids(
    hass: HomeAssistant, fake_client: FakeClient
) -> None:
    entry = await setup_entry(hass, make_entry(hass))
    devices = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    assert len(devices) == 1
    assert devices[0].entry_type is DeviceEntryType.SERVICE
    assert devices[0].identifiers == {(DOMAIN, "51000000001")}
    unique_ids = {
        e.unique_id for e in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    }
    assert unique_ids == {
        f"51000000001_{key}"
        for key in (
            "supply_rate",
            "delivery_rate",
            "total_rate",
            "delivery_rates_end",
            "last_bill_amount",
            "last_bill_date",
            "stale",
        )
    }
    assert hass.states.get(sensor_id(hass, "total_rate")).name == "Eversource 51000000001 Total rate"


async def test_the_same_rate_with_other_zeros_causes_no_state_change(
    hass: HomeAssistant, fake_client: FakeClient
) -> None:
    entry = await setup_entry(hass, make_entry(hass))
    changes: list[Event] = []

    @callback
    def only_ours(data: dict) -> bool:
        return data["entity_id"].startswith("sensor.eversource")

    hass.bus.async_listen(EVENT_STATE_CHANGED, changes.append, event_filter=only_ours)
    assert fake_client.usage.supply_rate == Decimal("0.2399000")
    fake_client.usage = replace(fake_client.usage, supply_rate=Decimal("0.2399"))
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert changes == []


async def test_a_new_supply_rate_changes_the_supply_and_total_states(
    hass: HomeAssistant, fake_client: FakeClient
) -> None:
    entry = await setup_entry(hass, make_entry(hass))
    fake_client.usage = replace(fake_client.usage, supply_rate=Decimal("0.1500"))
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(sensor_id(hass, "supply_rate")).state == "0.15"
    assert hass.states.get(sensor_id(hass, "total_rate")).state == "0.33635"
    assert hass.states.get(sensor_id(hass, "delivery_rate")).state == "0.18635"


async def test_the_last_bill_sensors_show_the_newest_period(
    hass: HomeAssistant, fake_client: FakeClient
) -> None:
    entry = await setup_entry(hass, make_entry(hass))
    amount = hass.states.get(sensor_id(hass, "last_bill_amount"))
    assert amount.state == "180.5"
    assert amount.attributes["unit_of_measurement"] == "USD"
    assert amount.attributes["device_class"] == "monetary"
    assert amount.name == "Eversource 51000000001 Last bill amount"
    day = hass.states.get(sensor_id(hass, "last_bill_date"))
    assert (day.state, day.attributes["device_class"]) == ("2026-12-15", "date")
    assert day.name == "Eversource 51000000001 Last bill date"

    newest = replace(
        fake_client.usage.periods[-1],
        start=date(2026, 12, 15), end=date(2027, 1, 14), days=30, charge=Decimal("201.37"),
    )
    fake_client.usage = replace(fake_client.usage, periods=(*fake_client.usage.periods, newest))
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(sensor_id(hass, "last_bill_amount")).state == "201.37"
    assert hass.states.get(sensor_id(hass, "last_bill_date")).state == "2027-01-14"


async def test_without_a_bill_the_last_bill_sensors_are_unknown(
    hass: HomeAssistant, fake_client: FakeClient
) -> None:
    fake_client.usage = replace(fake_client.usage, periods=())
    await setup_entry(hass, make_entry(hass))
    assert hass.states.get(sensor_id(hass, "last_bill_amount")).state == "unknown"
    assert hass.states.get(sensor_id(hass, "last_bill_date")).state == "unknown"
    assert hass.states.get(sensor_id(hass, "supply_rate")).state == "0.2399"
