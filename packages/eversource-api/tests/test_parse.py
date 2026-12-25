import json
from datetime import date
from decimal import Decimal

import pytest

from eversource_api._parse import parse_accounts, parse_usage
from eversource_api.exceptions import ParseError
from eversource_api.models import ServiceType


def test_parse_accounts(load):
    web_id, accounts = parse_accounts(json.loads(load("accounts.json")))
    assert web_id == "testuser"
    gas, electric = accounts
    assert (electric.billing_account, electric.service_type) == (51000000001, ServiceType.ELECTRIC)
    assert (electric.source_domain, electric.company_code, electric.status) == ("U4", "ME21", "A")
    assert (electric.is_closed, electric.is_residential, electric.has_smart_meter) == (False, True, False)
    assert [m.meter_number for m in electric.meters] == ["E0000001", "E0000009"]
    assert electric.meters[0].service_account_id == "5100000011"
    assert gas.service_type is ServiceType.GAS and gas.source_domain == "U1"


def test_parse_usage_electric(load):
    history = parse_usage(json.loads(load("usage_electric.json")))
    assert history.billing_account == 51000000001
    assert history.supply_rate == Decimal("0.2399000")
    assert len(history.periods) == 36
    assert [p.end for p in history.periods] == sorted(p.end for p in history.periods)
    last = history.latest
    assert (last.start, last.end, last.days) == (date(2026, 11, 15), date(2026, 12, 15), 30)
    assert (last.usage, last.unit, last.charge) == (Decimal("400.0"), "KWH", Decimal("180.5"))
    assert last.average_temperature == Decimal("40.0")


def test_parse_usage_gas_has_no_supply_rate(load):
    history = parse_usage(json.loads(load("usage_gas.json")))
    assert history.supply_rate is None
    assert history.latest.unit == "Therms" and history.latest.usage == Decimal("50.0")


def test_parse_usage_ignores_usage_start_date(load):
    payload = json.loads(load("usage_electric.json"))
    assert payload["usageDetails"][-1]["usageStartDate"].startswith("2026-12-20")
    assert parse_usage(payload).latest.start == date(2026, 11, 15)


@pytest.mark.parametrize("payload", [{}, {"usageDetails": None}, {"accountSwitcherItems": [{}]}])
def test_malformed_payload_raises_parse_error(payload):
    with pytest.raises(ParseError):
        parse_usage(payload) if "accountSwitcherItems" not in payload else parse_accounts(payload)


@pytest.mark.parametrize("rate", ["0.0000000", "0", "-0.1"])
def test_a_supply_rate_that_is_not_positive_counts_as_missing(load, rate):
    payload = json.loads(load("usage_electric.json"))
    payload["standardServiceRate"] = rate
    assert parse_usage(payload).supply_rate is None
