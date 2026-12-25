"""Import billed usage and cost as external statistics.

Eversource reports one number for each billing period. This module spreads each
number over the hours of its period. The hours are only a way to place the
numbers in the Energy dashboard. The total of a period is exact.
"""

import logging
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.models import (
    StatisticData,
    StatisticMeanType,
    StatisticMetaData,
)
from homeassistant.components.recorder.statistics import (
    async_add_external_statistics,
    statistics_during_period,
)
from homeassistant.const import UnitOfEnergy
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util
from homeassistant.util.unit_conversion import EnergyConverter

from eversource_api import BillingPeriod, UsageHistory

from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)

TIME_ZONE = "America/New_York"
# The stored rows before the first hour are read from this far back, to find the running sum.
LOOKBACK = timedelta(days=62)
TOLERANCE = 1e-6
_HOUR = timedelta(hours=1)
_PRECISION = Decimal("1E-12")


def _utc_midnight(day: date, tz: ZoneInfo) -> datetime:
    return datetime.combine(day, time.min, tzinfo=tz).astimezone(UTC)


def _spread(amount: Decimal, hours: int) -> list[Decimal]:
    """Split an amount into equal parts. The last part holds the rounding rest."""
    part = (amount / hours).quantize(_PRECISION)
    return [part] * (hours - 1) + [amount - part * (hours - 1)]


def hourly_totals(
    periods: tuple[BillingPeriod, ...] | list[BillingPeriod], tz: ZoneInfo
) -> dict[datetime, tuple[Decimal, Decimal]]:
    """Return kWh and USD for each UTC hour, sorted.

    A period runs from local midnight on its start date up to local midnight on
    its end date. Overlapping periods add up. A gap has no rows.
    """
    totals: dict[datetime, tuple[Decimal, Decimal]] = {}
    for period in periods:
        if period.unit.lower() != "kwh":
            _LOGGER.warning(
                "Skipping the period ending %s. Its unit is %s, not kWh",
                period.end,
                period.unit,
            )
            continue
        first_day = period.start if period.days >= 1 else period.end - timedelta(days=1)
        start = _utc_midnight(first_day, tz)
        hours = int((_utc_midnight(period.end, tz) - start) / _HOUR)
        if hours < 1:
            _LOGGER.warning("Skipping the period ending %s. It has no hours", period.end)
            continue
        for index, (usage, charge) in enumerate(
            zip(_spread(period.usage, hours), _spread(period.charge, hours), strict=True)
        ):
            hour = start + index * _HOUR
            old_usage, old_charge = totals.get(hour, (Decimal(0), Decimal(0)))
            totals[hour] = (old_usage + usage, old_charge + charge)
    return dict(sorted(totals.items()))


def _metadata(account: int, kind: str) -> StatisticMetaData:
    energy = kind == "energy"
    return StatisticMetaData(
        mean_type=StatisticMeanType.NONE,
        has_sum=True,
        name=f"Eversource {account} {kind}",
        source=DOMAIN,
        statistic_id=f"{DOMAIN}:{account}_{kind}",
        unit_class=EnergyConverter.UNIT_CLASS if energy else None,
        unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR if energy else "USD",
    )


async def _import_series(
    hass: HomeAssistant, metadata: StatisticMetaData, values: dict[datetime, Decimal]
) -> None:
    """Write the rows of one series, from the first row that differs."""
    statistic_id = metadata["statistic_id"]
    first = next(iter(values))
    result = await get_instance(hass).async_add_executor_job(
        statistics_during_period,
        hass,
        first - LOOKBACK,
        None,
        {statistic_id},
        "hour",
        None,
        {"state", "sum"},
    )
    base = Decimal(0)
    stored: dict[float, tuple[float, float]] = {}
    for row in result.get(statistic_id, []):
        if row["start"] < first.timestamp():
            # The rows are sorted, so the last one before the first hour wins.
            base = Decimal(row["sum"] or 0)
        else:
            stored[row["start"]] = (row["state"] or 0.0, row["sum"] or 0.0)

    # An hour that is stored but not in the history is kept, with a value of zero.
    hours = sorted(set(values) | {datetime.fromtimestamp(ts, UTC) for ts in stored})
    running = base
    rows: list[StatisticData] = []
    first_difference: int | None = None
    for hour in hours:
        value = values.get(hour, Decimal(0))
        running += value
        row = StatisticData(start=hour, state=float(value), sum=float(running))
        old = stored.get(hour.timestamp())
        if first_difference is None and (
            old is None
            or abs(old[0] - row["state"]) > TOLERANCE
            or abs(old[1] - row["sum"]) > TOLERANCE
        ):
            first_difference = len(rows)
        rows.append(row)
    if first_difference is None:
        return
    _LOGGER.debug(
        "Writing %d rows for %s from %s", len(rows) - first_difference, statistic_id,
        rows[first_difference]["start"],
    )
    async_add_external_statistics(hass, metadata, rows[first_difference:])


async def async_import_history(
    hass: HomeAssistant, account: int, history: UsageHistory
) -> None:
    """Import the billing periods as hourly statistics for energy and cost."""
    tz = await dt_util.async_get_time_zone(TIME_ZONE)
    assert tz is not None
    totals = hourly_totals(history.periods, tz)
    if not totals:
        return
    for index, kind in enumerate(("energy", "cost")):
        values = {hour: amounts[index] for hour, amounts in totals.items()}
        await _import_series(hass, _metadata(account, kind), values)
