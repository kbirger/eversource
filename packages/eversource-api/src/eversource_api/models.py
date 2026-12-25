"""Frozen data models."""

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Literal


class ServiceType(StrEnum):
    ELECTRIC = "electric"
    GAS = "gas"


@dataclass(frozen=True, slots=True)
class Meter:
    service_account_id: str
    meter_number: str
    meter_type: str


@dataclass(frozen=True, slots=True)
class Account:
    billing_account: int
    service_type: ServiceType
    source_domain: str
    company_code: str
    status: str
    is_closed: bool
    is_residential: bool
    has_smart_meter: bool
    meters: tuple[Meter, ...]
    stale_since: datetime | None = None  # set when a refresh failed


@dataclass(frozen=True, slots=True)
class BillingPeriod:
    start: date
    end: date
    days: int
    usage: Decimal
    unit: str
    charge: Decimal
    average_temperature: Decimal | None

    @property
    def average_rate(self) -> Decimal | None:
        """Charge per unit, including fixed fees. None when usage is zero."""
        return self.charge / self.usage if self.usage else None


@dataclass(frozen=True, slots=True)
class UsageHistory:
    billing_account: int
    periods: tuple[BillingPeriod, ...]
    supply_rate: Decimal | None
    stale_since: datetime | None = None  # set when a refresh failed

    @property
    def latest(self) -> BillingPeriod | None:
        return self.periods[-1] if self.periods else None


@dataclass(frozen=True, slots=True)
class Town:
    id: str
    title: str


@dataclass(frozen=True, slots=True)
class DeliveryComponent:
    name: str
    rate: Decimal
    unit: Literal["month", "kWh"]
    season: Literal["summer", "winter"] | None
    area: str | None


@dataclass(frozen=True, slots=True)
class DeliverySchedule:
    title: str
    rate_classes: tuple[str, ...]
    effective_from: date | None
    effective_to: date | None
    components: tuple[DeliveryComponent, ...]
    stale_since: datetime | None = None  # set when a refresh failed


@dataclass(frozen=True, slots=True)
class RateSummary:
    rate_class: str
    supply_rate: Decimal
    delivery_rate: Decimal
    total_rate: Decimal
    fixed_monthly: Decimal
    effective_from: date | None
    effective_to: date | None
    stale: bool = False
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class BillComparison:
    period: BillingPeriod
    expected: Decimal
    actual: Decimal
    difference: Decimal
