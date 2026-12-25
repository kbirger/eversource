"""Turn JSON replies into models. No network access."""

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta
from decimal import Decimal

from .exceptions import ParseError
from .models import Account, BillingPeriod, Meter, ServiceType, UsageHistory


@contextmanager
def _parsing(what: str) -> Iterator[None]:
    """Report payload problems as ParseError without echoing field values."""
    try:
        yield
    except KeyError as err:
        raise ParseError(f"{what}: missing field {err.args[0]!r}") from None
    except (TypeError, ValueError, ArithmeticError):
        raise ParseError(f"{what}: a field has an unexpected type or value") from None


def _decimal(value: object) -> Decimal:
    return Decimal(str(value))


def _meter(item: dict) -> Meter:
    return Meter(
        service_account_id=str(item["serviceaccountid"] or ""),
        meter_number=(item["meternumber"] or "").replace(" ", ""),
        meter_type=item["metertype"] or "",
    )


def _account(item: dict) -> Account:
    return Account(
        billing_account=int(item["billingAccountIdentifier"]),
        service_type=ServiceType(item["type"]),
        source_domain=item["sourceDomain"],
        company_code=item["companyCode"],
        status=item["status"],
        is_closed=bool(item["isClosed"]),
        is_residential=bool(item["isResidential"]),
        has_smart_meter=not item["showNonAmiMessage"],
        meters=tuple(_meter(m) for m in item["serviceMeterDetails"] or ()),
    )


def parse_accounts(payload: dict) -> tuple[str, list[Account]]:
    """Return the web ID and the accounts."""
    with _parsing("account list"):
        return payload["webId"], [_account(i) for i in payload["accountSwitcherItems"]]


def _period(item: dict) -> BillingPeriod:
    # usageStartDate holds the time of the request, so compute the start.
    end = datetime.fromisoformat(item["usageEndDate"]).date()
    days = int(item["numberOfDays"])
    temperature = item["averageDailyTemperature"]
    return BillingPeriod(
        start=end - timedelta(days=days),
        end=end,
        days=days,
        usage=_decimal(item["usageConsumption"]),
        unit=item["unitOfMeasure"],
        charge=_decimal(item["usageCharge"]),
        average_temperature=None if temperature is None else _decimal(temperature),
    )


def parse_usage(payload: dict) -> UsageHistory:
    """Return the billing periods, oldest first, and the supply rate."""
    with _parsing("usage history"):
        periods = sorted((_period(i) for i in payload["usageDetails"]), key=lambda p: p.end)
        text = payload["standardServiceRate"]
        rate = _decimal(text) if text else None
        return UsageHistory(
            billing_account=int(payload["billingAccountIdentifier"]),
            periods=tuple(periods),
            # A total without supply would look valid, so zero counts as missing.
            supply_rate=rate if rate is not None and rate > 0 else None,
        )
