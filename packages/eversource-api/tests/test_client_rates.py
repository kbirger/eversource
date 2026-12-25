import json
import re
from datetime import date
from decimal import Decimal

import pytest
from conftest import calls

from eversource_api import rates
from eversource_api._parse import parse_accounts
from eversource_api.exceptions import ConfigurationError, ParseError
from eversource_api.models import Town
from eversource_api.tariff import parse_delivery_schedules

SITE = "https://www.eversource.com"
RATES_URL = (SITE + "/residential/account-billing/manage-bill/about-your-bill"
             "/rates-tariffs/electric-delivery-rates")
SLOTTER = f"{SITE}/esapi/personalization/regions/segmentslotter/by-town/id-ma"
ACCOUNTS = re.compile(r"https://www\.eversource\.com/account/api/account\?.*")
USAGE = re.compile(r"https://www\.eversource\.com/billing/api/usage/usage\?.*")


@pytest.fixture
def accounts(load):
    return parse_accounts(json.loads(load("accounts.json")))[1]


def mock_rates_page(mocked, load, page="delivery_rates_ema.html", slot="true"):
    mocked.get(RATES_URL, body=load("delivery_rates_no_town.html"))
    mocked.get(SLOTTER, body=slot, headers={"Set-Cookie": ".PERSONALIZATION=p1; path=/"})
    mocked.get(RATES_URL, body=load(page))


def mock_account_data(mocked, load, usage="usage_electric.json"):
    mocked.get(ACCOUNTS, body=load("accounts.json"))
    mocked.get(USAGE, body=load(usage))


def all_requests(mocked):
    return [(url, call) for (_, url), made in mocked.requests.items() for call in made]


async def test_find_towns(client, mocked):
    mocked.get(f"{SITE}/esapi/search/towns/typeahead/Boston?max=50", payload=[
        {"Id": "id-ct", "Title": "Boston, CT"}, {"Id": "id-ma", "Title": "Boston, MA"}])
    assert await client.find_towns("Boston") == [
        Town("id-ct", "Boston, CT"), Town("id-ma", "Boston, MA")]
    [(_, call)] = all_requests(mocked)
    assert call.kwargs["headers"]["Content-Type"] == "application/json"
    assert "Authorization" not in call.kwargs["headers"]


async def test_find_towns_encodes_the_text(client, mocked):
    mocked.get(re.compile(r".*/typeahead/.*"), payload=[])
    assert await client.find_towns("West Tisbury") == []
    [(url, _)] = all_requests(mocked)
    assert url.raw_path.endswith("/typeahead/West%20Tisbury")
    assert url.query["max"] == "50"


async def test_get_delivery_schedules_selects_the_town_then_reads_the_page(client, mocked, load):
    mock_rates_page(mocked, load)
    assert len(await client.get_delivery_schedules("id-ma")) == 3
    page_calls = calls(mocked, "GET", "electric-delivery-rates")
    assert len(page_calls) == 2 and len(calls(mocked, "GET", "segmentslotter")) == 1
    assert page_calls[-1][1].kwargs["headers"]["Cookie"] == ".PERSONALIZATION=p1"
    assert all("Authorization" not in c.kwargs["headers"] for _, c in all_requests(mocked))


async def test_slotter_reply_other_than_true_raises_configuration_error(client, mocked, load):
    mock_rates_page(mocked, load, slot="false")
    with pytest.raises(ConfigurationError, match="town"):
        await client.get_delivery_schedules("id-ma")


async def test_page_without_tables_raises_parse_error(client, mocked, load):
    mock_rates_page(mocked, load, page="delivery_rates_no_town.html")
    with pytest.raises(ParseError):
        await client.get_delivery_schedules("id-ma")


async def test_get_rate_summary_for_the_electric_account(client, mocked, load, accounts):
    mock_account_data(mocked, load)
    mock_rates_page(mocked, load)
    summary = await client.get_rate_summary(
        accounts[1], town_id="id-ma", area="Greater Boston", on=date(2026, 12, 15))
    assert (summary.supply_rate, summary.delivery_rate, summary.total_rate,
            summary.fixed_monthly) == (Decimal("0.2399000"), Decimal("0.18635"),
                                       Decimal("0.4262500"), Decimal("10.00"))
    assert summary.rate_class == "R1"


async def test_get_rate_summary_defaults_on_to_today(client, mocked, load, accounts):
    mock_account_data(mocked, load)
    mock_rates_page(mocked, load)
    summary = await client.get_rate_summary(
        accounts[1], town_id="id-ma", rate_class="R1HP", area="Greater Boston")
    heat_pump = parse_delivery_schedules(load("delivery_rates_ema.html"))[1]
    assert summary.delivery_rate == rates.delivery_rate(heat_pump, date.today(), "Greater Boston")


async def test_get_rate_summary_without_supply_rate_raises_configuration_error(
        client, mocked, load, accounts):
    mock_account_data(mocked, load, usage="usage_gas.json")
    with pytest.raises(ConfigurationError, match="supply rate"):
        await client.get_rate_summary(accounts[0], town_id="id-ma")
