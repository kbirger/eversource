from datetime import date
from decimal import Decimal as D

import pytest

from eversource_api import rates
from eversource_api.exceptions import ParseError
from eversource_api.tariff import parse_delivery_schedules


@pytest.fixture
def schedules(load):
    return parse_delivery_schedules(load("delivery_rates_ema.html"))


def test_three_schedules_with_titles_classes_and_dates(schedules):
    assert [s.title for s in schedules] == [
        "Residential, Non-Heating", "Residential Heat Pump Service", "Residential, Heating"]
    assert [s.rate_classes for s in schedules] == [("R1", "R2"), ("R1HP", "R2HP"), ("R3", "R4")]
    assert all((s.effective_from, s.effective_to) == (date(2026, 9, 1), date(2026, 12, 31)) for s in schedules)


def test_r1_components(schedules):
    by_name = {(c.name, c.area): c for c in schedules[0].components}
    assert len(schedules[0].components) == 13
    customer = by_name[("Customer Charge", None)]
    assert (customer.rate, customer.unit) == (D("10.00"), "month")
    assert by_name[("Distribution Energy Charge", None)].rate == D("0.09837")
    assert by_name[("Transition Energy Charge", None)].rate == D("-0.00077")
    assert by_name[("Energy Efficiency Charge", "Greater Boston, Cambridge and South Shore")].rate == D("0.02292")
    assert by_name[("Energy Efficiency Charge", "Cape Cod and Martha's Vineyard")].rate == D("0.03738")
    assert all(c.season is None for c in schedules[0].components)


def test_heat_pump_components_have_seasons(schedules):
    seasonal = {(c.name, c.season): c.rate for c in schedules[1].components if c.season}
    assert seasonal == {
        ("Distribution Energy Charge", "summer"): D("0.09837"),
        ("Distribution Energy Charge", "winter"): D("0.05286"),
        ("Transmission Charge", "summer"): D("0.04673"),
        ("Transmission Charge", "winter"): D("0.01492"),
    }


def test_parsed_rates_give_the_known_sums(schedules):
    dec = date(2026, 12, 15)
    assert rates.delivery_rate(schedules[0], dec, "Greater Boston") == D("0.18635")
    assert rates.delivery_rate(schedules[1], dec, "Greater Boston") == D("0.10807")
    assert rates.fixed_monthly(schedules[2]) == D("10.00")


def test_r3_keeps_seven_decimal_places(schedules):
    transition = next(c for c in schedules[2].components if c.name == "Transition Energy Charge")
    assert transition.rate == D("-0.0004477")


def test_page_without_town_raises_parse_error(load):
    with pytest.raises(ParseError, match="town"):
        parse_delivery_schedules(load("delivery_rates_no_town.html"))


def test_unreadable_rate_cell_raises_parse_error(load):
    broken = load("delivery_rates_ema.html").replace("$0.09837", "see tariff")
    with pytest.raises(ParseError, match="Distribution Energy Charge"):
        parse_delivery_schedules(broken)


def test_unknown_note_on_a_charge_is_an_error_not_an_area(load):
    page = load("delivery_rates_ema.html").replace(
        "Transmission Charge</td>", "Transmission Charge (first 600 kWh)</td>")
    with pytest.raises(ParseError, match="first 600 kWh"):
        parse_delivery_schedules(page)
