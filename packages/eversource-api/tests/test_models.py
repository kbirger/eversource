from datetime import date
from decimal import Decimal

from eversource_api import exceptions as exc
from eversource_api.models import BillingPeriod, UsageHistory


def period(usage: str, charge: str, end: date = date(2026, 12, 15)) -> BillingPeriod:
    return BillingPeriod(start=date(2026, 11, 15), end=end, days=30, usage=Decimal(usage),
                         unit="KWH", charge=Decimal(charge), average_temperature=Decimal("42"))


def test_average_rate_divides_charge_by_usage():
    assert period("500", "200.00").average_rate == Decimal("0.4")


def test_average_rate_is_none_for_zero_usage():
    assert period("0", "10.00").average_rate is None


def test_latest_is_last_period_and_none_for_empty_history():
    older = period("1", "1", end=date(2026, 11, 15))
    newer = period("2", "2", end=date(2026, 12, 15))
    assert UsageHistory(1, (older, newer), None).latest is newer
    assert UsageHistory(1, (), None).latest is None


def test_exception_hierarchy():
    for cls in (exc.AuthenticationError, exc.ApiError, exc.ParseError, exc.ConfigurationError):
        assert issubclass(cls, exc.EversourceError)
    assert issubclass(exc.MfaRequiredError, exc.AuthenticationError)
    err = exc.ApiError(503, "/billing/api/usage/usage")
    assert (err.status, err.path) == (503, "/billing/api/usage/usage")
