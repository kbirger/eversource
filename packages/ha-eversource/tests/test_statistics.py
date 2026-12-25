"""Tests for the statistics import. They run against the real recorder."""

import json
import logging
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest
from conftest import FIXTURES, FakeClient, make_entry, setup_entry
from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.statistics import (
    get_metadata,
    statistics_during_period,
)
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.components.recorder.common import (
    async_wait_recording_done,
)

from custom_components.eversource import statistics
from custom_components.eversource.statistics import async_import_history, hourly_totals
from eversource_api import BillingPeriod, UsageHistory
from eversource_api._parse import parse_usage

NY = ZoneInfo("America/New_York")
ACCOUNT = 51000000001
ENERGY = f"eversource:{ACCOUNT}_energy"
COST = f"eversource:{ACCOUNT}_cost"


def period(start: date, end: date, usage: str, charge: str, unit: str = "kWh") -> BillingPeriod:
    return BillingPeriod(
        start=start,
        end=end,
        days=(end - start).days,
        usage=Decimal(usage),
        unit=unit,
        charge=Decimal(charge),
        average_temperature=None,
    )


def fixture_periods() -> tuple[BillingPeriod, ...]:
    history = parse_usage(json.loads((FIXTURES / "usage_electric.json").read_text()))
    return history.periods


def history_of(periods) -> UsageHistory:
    return UsageHistory(ACCOUNT, tuple(periods), Decimal("0.2399"))


def next_period(last: BillingPeriod) -> BillingPeriod:
    return period(last.end, last.end + timedelta(days=31), "500.5", "201.25")


def hours_of(p: BillingPeriod) -> list[datetime]:
    return list(hourly_totals([p], NY))


# hourly_totals


def test_thirty_days_have_720_hours_and_keep_the_exact_totals() -> None:
    p = period(date(2026, 6, 1), date(2026, 7, 1), "617.3", "262.97")
    totals = hourly_totals([p], NY)
    assert len(totals) == 720
    assert list(totals) == sorted(totals)
    assert all(h.tzinfo is UTC and h.minute == 0 for h in totals)
    assert abs(sum(u for u, _ in totals.values()) - p.usage) < Decimal("1e-9")
    assert abs(sum(c for _, c in totals.values()) - p.charge) < Decimal("1e-9")
    first = totals[datetime(2026, 6, 1, 4, tzinfo=UTC)]
    assert abs(first[0] - Decimal("617.3") / 720) < Decimal("1e-9")


def test_the_first_hour_starts_at_local_midnight() -> None:
    totals = hourly_totals([period(date(2026, 6, 1), date(2026, 6, 2), "24", "12")], NY)
    assert list(totals)[0] == datetime(2026, 6, 1, 4, tzinfo=UTC)
    assert list(totals)[-1] == datetime(2026, 6, 2, 3, tzinfo=UTC)


def test_the_fall_back_period_has_one_hour_more_and_keeps_the_totals() -> None:
    p = period(date(2026, 10, 15), date(2026, 11, 15), "700", "300.01")
    totals = hourly_totals([p], NY)
    assert len(totals) == 31 * 24 + 1
    assert abs(sum(u for u, _ in totals.values()) - p.usage) < Decimal("1e-9")
    assert abs(sum(c for _, c in totals.values()) - p.charge) < Decimal("1e-9")


def test_the_spring_forward_period_has_one_hour_less_and_keeps_the_totals() -> None:
    p = period(date(2026, 2, 20), date(2026, 3, 20), "700", "300.01")
    totals = hourly_totals([p], NY)
    assert len(totals) == 28 * 24 - 1
    assert abs(sum(u for u, _ in totals.values()) - p.usage) < Decimal("1e-9")
    assert abs(sum(c for _, c in totals.values()) - p.charge) < Decimal("1e-9")


def test_overlapping_periods_add_up_and_a_gap_has_no_rows() -> None:
    first = period(date(2026, 6, 1), date(2026, 6, 11), "240", "100")
    overlap = period(date(2026, 6, 6), date(2026, 6, 16), "480", "200")
    after_gap = period(date(2026, 6, 20), date(2026, 6, 21), "24", "12")
    totals = hourly_totals([first, overlap, after_gap], NY)
    both = datetime(2026, 6, 7, 12, tzinfo=UTC)
    usage, charge = totals[both]
    assert abs(usage - 3) < Decimal("1e-9")
    assert abs(charge - Decimal("1.25")) < Decimal("1e-9")
    gap = datetime(2026, 6, 18, 12, tzinfo=UTC)
    assert gap not in totals
    assert len(totals) == 15 * 24 + 24
    assert abs(sum(u for u, _ in totals.values()) - Decimal(744)) < Decimal("1e-9")


def test_a_period_without_days_covers_the_day_before_its_end() -> None:
    p = replace(period(date(2026, 6, 2), date(2026, 6, 2), "5", "2"), days=0)
    assert len(hourly_totals([p], NY)) == 24
    assert list(hourly_totals([p], NY))[0] == datetime(2026, 6, 1, 4, tzinfo=UTC)


def test_other_units_are_skipped_with_a_warning(caplog: pytest.LogCaptureFixture) -> None:
    gas = period(date(2026, 6, 1), date(2026, 6, 2), "5", "2", unit="CCF")
    kwh = period(date(2026, 6, 2), date(2026, 6, 3), "24", "12", unit="KWH")
    with caplog.at_level(logging.WARNING):
        totals = hourly_totals([gas, kwh], NY)
    assert len(totals) == 24
    assert "CCF" in caplog.text


# The recorder


async def stored(hass: HomeAssistant, statistic_id: str) -> list[dict]:
    await async_wait_recording_done(hass)
    result = await get_instance(hass).async_add_executor_job(
        statistics_during_period,
        hass,
        datetime(2000, 1, 1, tzinfo=UTC),
        None,
        {statistic_id},
        "hour",
        None,
        {"state", "sum"},
    )
    return result.get(statistic_id, [])


def changes_of(rows: list[dict]) -> dict[float, float]:
    """The change of the sum at each hour. The first row counts from zero."""
    previous = 0.0
    changes = {}
    for row in rows:
        changes[row["start"]] = row["sum"] - previous
        previous = row["sum"]
    return changes


def total_in(rows: list[dict], p: BillingPeriod) -> float:
    changes = changes_of(rows)
    return sum(changes[h.timestamp()] for h in hours_of(p) if h.timestamp() in changes)


async def run_import(hass: HomeAssistant, periods) -> None:
    await async_import_history(hass, ACCOUNT, history_of(periods))
    await async_wait_recording_done(hass)


async def test_importing_all_fixture_periods_gives_the_exact_totals(hass: HomeAssistant) -> None:
    periods = fixture_periods()
    await run_import(hass, periods)
    energy, cost = await stored(hass, ENERGY), await stored(hass, COST)
    assert energy[-1]["sum"] == pytest.approx(float(sum(p.usage for p in periods)), abs=1e-6)
    assert cost[-1]["sum"] == pytest.approx(float(sum(p.charge for p in periods)), abs=1e-6)
    assert len(energy) == len(cost) == len(hourly_totals(periods, NY))


async def test_the_statistics_have_the_documented_metadata(hass: HomeAssistant) -> None:
    await run_import(hass, fixture_periods()[:1])
    found = await get_instance(hass).async_add_executor_job(
        lambda: get_metadata(hass, statistic_ids={ENERGY, COST})
    )
    energy, cost = found[ENERGY][1], found[COST][1]
    assert (energy["unit_of_measurement"], energy["unit_class"]) == ("kWh", "energy")
    assert energy["name"] == f"Eversource {ACCOUNT} energy"
    assert (cost["unit_of_measurement"], cost["unit_class"]) == ("USD", None)
    assert cost["name"] == f"Eversource {ACCOUNT} cost"
    assert energy["has_sum"] and cost["has_sum"]
    assert energy["source"] == cost["source"] == "eversource"


async def test_the_oldest_period_leaving_the_window_keeps_the_totals_going(
    hass: HomeAssistant,
) -> None:
    periods = [*fixture_periods(), next_period(fixture_periods()[-1])]
    assert len(periods) == 37
    await run_import(hass, periods[:36])
    await run_import(hass, periods[1:37])
    for series, attribute in ((ENERGY, "usage"), (COST, "charge")):
        rows = await stored(hass, series)
        for p in periods:
            assert total_in(rows, p) == pytest.approx(float(getattr(p, attribute)), abs=1e-6)
        assert rows[-1]["sum"] == pytest.approx(
            float(sum(getattr(p, attribute) for p in periods)), abs=1e-6
        )
        assert min(changes_of(rows).values()) >= -1e-9


async def test_a_corrected_bill_replaces_the_old_values(hass: HomeAssistant) -> None:
    periods = list(fixture_periods())
    await run_import(hass, periods)
    periods[20] = replace(periods[20], charge=periods[20].charge + Decimal("50"))
    await run_import(hass, periods)
    rows = await stored(hass, COST)
    assert rows[-1]["sum"] == pytest.approx(float(sum(p.charge for p in periods)), abs=1e-6)
    assert total_in(rows, periods[20]) == pytest.approx(float(periods[20].charge), abs=1e-6)
    assert total_in(rows, periods[21]) == pytest.approx(float(periods[21].charge), abs=1e-6)
    energy = await stored(hass, ENERGY)
    assert energy[-1]["sum"] == pytest.approx(float(sum(p.usage for p in periods)), abs=1e-6)


async def test_a_period_that_disappears_is_written_as_zero(hass: HomeAssistant) -> None:
    periods = list(fixture_periods())
    await run_import(hass, periods)
    lost = periods.pop(20)
    await run_import(hass, periods)
    rows = await stored(hass, ENERGY)
    assert total_in(rows, lost) == pytest.approx(0.0, abs=1e-6)
    assert rows[-1]["sum"] == pytest.approx(float(sum(p.usage for p in periods)), abs=1e-6)
    lost_rows = [r for r in rows if r["start"] in {h.timestamp() for h in hours_of(lost)}]
    assert lost_rows
    assert all(r["state"] == 0 for r in lost_rows)


async def test_a_second_import_of_the_same_data_writes_nothing(hass: HomeAssistant) -> None:
    periods = fixture_periods()
    await run_import(hass, periods)
    with patch.object(
        statistics, "async_add_external_statistics", wraps=statistics.async_add_external_statistics
    ) as writer:
        await run_import(hass, periods)
        assert writer.call_count == 0


async def test_one_new_period_writes_only_its_own_rows(hass: HomeAssistant) -> None:
    periods = list(fixture_periods())
    await run_import(hass, periods)
    new = next_period(periods[-1])
    with patch.object(
        statistics, "async_add_external_statistics", wraps=statistics.async_add_external_statistics
    ) as writer:
        await run_import(hass, [*periods, new])
    assert writer.call_count == 2
    for call in writer.call_args_list:
        written = list(call.args[2])
        assert [row["start"] for row in written] == hours_of(new)
    rows = await stored(hass, ENERGY)
    assert rows[-1]["sum"] == pytest.approx(
        float(sum(p.usage for p in [*periods, new])), abs=1e-6
    )


async def test_an_empty_history_writes_nothing(hass: HomeAssistant) -> None:
    with patch.object(statistics, "async_add_external_statistics") as writer:
        await async_import_history(hass, ACCOUNT, history_of([]))
    assert writer.call_count == 0


# The coordinator


async def test_the_coordinator_imports_after_a_good_update_and_skips_equal_periods(
    hass: HomeAssistant, fake_client: FakeClient
) -> None:
    with patch(
        "custom_components.eversource.coordinator.async_import_history",
        wraps=statistics.async_import_history,
    ) as importer:
        entry = await setup_entry(hass, make_entry(hass))
        assert importer.call_count == 1
        await entry.runtime_data.async_refresh()
        await entry.runtime_data.async_refresh()
        assert importer.call_count == 1
        fake_client.usage = replace(
            fake_client.usage,
            periods=(*fake_client.usage.periods, next_period(fake_client.usage.periods[-1])),
        )
        await entry.runtime_data.async_refresh()
        assert importer.call_count == 2
    rows = await stored(hass, ENERGY)
    assert rows[-1]["sum"] == pytest.approx(
        float(sum(p.usage for p in fake_client.usage.periods)), abs=1e-6
    )


async def test_a_failed_import_does_not_fail_the_update_and_is_tried_again(
    hass: HomeAssistant, fake_client: FakeClient
) -> None:
    with patch(
        "custom_components.eversource.coordinator.async_import_history",
        side_effect=[RuntimeError("recorder down"), None],
    ) as importer:
        entry = await setup_entry(hass, make_entry(hass))
        assert entry.runtime_data.last_update_success
        await entry.runtime_data.async_refresh()
        assert importer.call_count == 2
