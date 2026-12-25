from datetime import date
from decimal import Decimal as D

import pytest

from eversource_api import rates
from eversource_api.exceptions import ConfigurationError, ParseError
from eversource_api.models import BillingPeriod, DeliverySchedule
from eversource_api.models import DeliveryComponent as C

GB, CAPE = "Greater Boston, Cambridge and South Shore", "Cape Cod and Martha's Vineyard"
R1 = DeliverySchedule("Residential, Non-Heating", ("R1", "R2"), date(2026, 9, 1), date(2026, 12, 31), (
    C("Customer Charge", D("10.00"), "month", None, None),
    C("Distribution Energy Charge", D("0.09837"), "kWh", None, None),
    C("Transition Energy Charge", D("-0.00077"), "kWh", None, None),
    C("Transmission Charge", D("0.04673"), "kWh", None, None),
    C("Other Charges", D("0.01910"), "kWh", None, None),
    C("Energy Efficiency Charge", D("0.02292"), "kWh", None, GB),
    C("Energy Efficiency Charge", D("0.03738"), "kWh", None, CAPE),
))
HP = DeliverySchedule("Residential Heat Pump Service", ("R1HP", "R2HP"), None, None, (
    C("Customer Charge", D("10.00"), "month", None, None),
    C("Distribution Energy Charge", D("0.09837"), "kWh", "summer", None),
    C("Distribution Energy Charge", D("0.05286"), "kWh", "winter", None),
))
DEC = date(2026, 12, 15)


def test_season_boundaries():
    assert rates.season_for(date(2026, 5, 1)) == "summer"
    assert rates.season_for(date(2026, 10, 31)) == "summer"
    assert rates.season_for(date(2026, 11, 1)) == "winter"
    assert rates.season_for(date(2026, 4, 30)) == "winter"


def test_delivery_rate_selects_area_case_insensitive_substring():
    assert rates.delivery_rate(R1, DEC, "greater boston") == D("0.18635")
    assert rates.delivery_rate(R1, DEC, "Cape Cod") == D("0.20081")


@pytest.mark.parametrize("area", [None, "Nantucket", "c"])
def test_delivery_rate_rejects_missing_unknown_or_ambiguous_area(area):
    with pytest.raises(ConfigurationError):
        rates.delivery_rate(R1, DEC, area)


def test_delivery_rate_selects_season():
    assert rates.delivery_rate(HP, date(2026, 7, 13), None) == D("0.09837")
    assert rates.delivery_rate(HP, DEC, None) == D("0.05286")


def test_delivery_rate_without_energy_components_is_an_error_not_zero():
    fixed_only = DeliverySchedule("x", ("R1",), None, None, (R1.components[0],))
    with pytest.raises(ParseError):
        rates.delivery_rate(fixed_only, DEC, None)


def test_fixed_monthly():
    assert rates.fixed_monthly(R1) == D("10.00")


def test_find_schedule_is_case_insensitive_and_lists_known_classes_on_error():
    assert rates.find_schedule([R1, HP], "r1hp") is HP
    with pytest.raises(ConfigurationError, match="R1, R2, R1HP, R2HP"):
        rates.find_schedule([R1, HP], "G1")


def test_summarize_and_compare_bill_reproduce_a_bill():
    summary = rates.summarize(R1, rate_class="R1", supply_rate=D("0.2399000"), on=DEC, area="Greater Boston")
    assert (summary.delivery_rate, summary.total_rate, summary.fixed_monthly) == (D("0.18635"), D("0.42625"), D("10.00"))
    assert (summary.effective_from, summary.effective_to) == (date(2026, 9, 1), date(2026, 12, 31))
    bill = BillingPeriod(date(2026, 11, 15), DEC, 30, D("400.0"), "KWH", D("180.5"), None)
    result = rates.compare_bill(bill, summary)
    assert (result.expected, result.actual, result.difference) == (D("180.50"), D("180.50"), D("0.00"))


def test_compare_bill_difference_is_actual_minus_expected():
    summary = rates.summarize(R1, rate_class="R1", supply_rate=D("0.2399"), on=DEC, area="Greater Boston")
    bill = BillingPeriod(date(2026, 11, 15), DEC, 30, D("400"), "KWH", D("181.60"), None)
    assert rates.compare_bill(bill, summary).difference == D("1.10")


def test_two_rows_for_the_same_charge_are_an_error_not_a_sum():
    # What the parser returns when the page drops the area labels.
    unlabelled = DeliverySchedule("x", ("R1",), None, None, (
        C("Energy Efficiency Charge", D("0.02292"), "kWh", None, None),
        C("Energy Efficiency Charge", D("0.03738"), "kWh", None, None),
    ))
    with pytest.raises(ParseError, match="Energy Efficiency Charge"):
        rates.delivery_rate(unlabelled, DEC, "Greater Boston")


def test_an_area_for_a_schedule_without_areas_is_an_error():
    with pytest.raises(ConfigurationError, match="no areas"):
        rates.delivery_rate(HP, DEC, "Greater Boston")


@pytest.mark.parametrize(("on", "ended"), [(date(2026, 12, 31), False), (date(2027, 1, 1), True)])
def test_rates_past_their_end_date_are_marked_also_when_newly_read(on, ended):
    summary = rates.summarize(
        R1, rate_class="R1", supply_rate=D("0.2399"), on=on, area="Greater Boston")
    assert summary.stale is ended
    assert any("ended on 2026-12-31" in w for w in summary.warnings) is ended
