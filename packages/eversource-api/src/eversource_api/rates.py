"""Rate arithmetic. No network access."""

from collections import Counter
from collections.abc import Sequence
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal

from .exceptions import ConfigurationError, ParseError
from .models import BillComparison, BillingPeriod, DeliverySchedule, RateSummary

_CENT = Decimal("0.01")


def season_for(day: date) -> Literal["summer", "winter"]:
    return "summer" if 5 <= day.month <= 10 else "winter"


def find_schedule(schedules: Sequence[DeliverySchedule], rate_class: str) -> DeliverySchedule:
    wanted = rate_class.upper()
    for schedule in schedules:
        if wanted in (c.upper() for c in schedule.rate_classes):
            return schedule
    known = ", ".join(c for s in schedules for c in s.rate_classes)
    raise ConfigurationError(f"unknown rate class {rate_class!r}. Known classes: {known}")


def _match_area(schedule: DeliverySchedule, area: str | None) -> str | None:
    """Return the one area of the schedule that the caller's text selects."""
    areas = list(dict.fromkeys(c.area for c in schedule.components if c.area is not None))
    if not areas:
        return None
    matches = [a for a in areas if area and area.casefold() in a.casefold()]
    if len(matches) != 1:
        raise ConfigurationError(f"area {area!r} must select one of: {'; '.join(areas)}")
    return matches[0]


def delivery_rate(schedule: DeliverySchedule, on: date, area: str | None) -> Decimal:
    """Sum of the per-kWh delivery components for a date and an area."""
    selected = _match_area(schedule, area)
    season = season_for(on)
    rows = [
        c
        for c in schedule.components
        if c.unit == "kWh" and c.season in (None, season) and c.area in (None, selected)
    ]
    if not rows:
        raise ParseError(f"no per-kWh delivery components in schedule {schedule.title!r}")
    names = Counter(c.name for c in rows)
    if repeated := [name for name, count in names.items() if count > 1]:
        raise ParseError(f"more than one rate applies for: {', '.join(repeated)}")
    # Checked last: repeated rows mean that the page lost its area labels.
    if area and selected is None:
        raise ConfigurationError(
            f"schedule {schedule.title!r} lists no areas, so give no area"
        )
    return sum((c.rate for c in rows), Decimal(0))


def fixed_monthly(schedule: DeliverySchedule) -> Decimal:
    return sum((c.rate for c in schedule.components if c.unit == "month"), Decimal(0))


def summarize(
    schedule: DeliverySchedule,
    *,
    rate_class: str,
    supply_rate: Decimal,
    on: date,
    area: str | None,
    usage_stale_since: datetime | None = None,
) -> RateSummary:
    warnings = tuple(
        f"{what} could not be refreshed. This value was read on {since:%Y-%m-%d}"
        for what, since in (
            ("the supply rate", usage_stale_since),
            ("the delivery rates", schedule.stale_since),
        )
        if since is not None
    )
    ended = schedule.effective_to
    if ended is not None and ended < on:
        warnings += (f"the delivery rates ended on {ended}. New rates can be different",)
    delivery = delivery_rate(schedule, on, area)
    return RateSummary(
        rate_class=rate_class,
        supply_rate=supply_rate,
        delivery_rate=delivery,
        total_rate=supply_rate + delivery,
        fixed_monthly=fixed_monthly(schedule),
        effective_from=schedule.effective_from,
        effective_to=schedule.effective_to,
        stale=bool(warnings),
        warnings=warnings,
    )


def _cents(amount: Decimal) -> Decimal:
    return amount.quantize(_CENT, rounding=ROUND_HALF_UP)


def compare_bill(period: BillingPeriod, summary: RateSummary) -> BillComparison:
    expected = _cents(period.usage * summary.total_rate + summary.fixed_monthly)
    actual = _cents(period.charge)
    return BillComparison(period, expected, actual, actual - expected)
