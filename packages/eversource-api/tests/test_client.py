import json
import re

import aiohttp
import pytest
from conftest import calls

from eversource_api._parse import parse_accounts
from eversource_api.auth import DEFAULT_USER_AGENT
from eversource_api.client import EversourceClient
from eversource_api.exceptions import ApiError, ParseError

ACCOUNTS = re.compile(r"https://www\.eversource\.com/account/api/account\?.*")
USAGE = re.compile(r"https://www\.eversource\.com/billing/api/usage/usage\?.*")


@pytest.fixture
def electric(load):
    return parse_accounts(json.loads(load("accounts.json")))[1][1]


@pytest.fixture
def replies(mocked, load):
    mocked.get(ACCOUNTS, body=load("accounts.json"), repeat=True)
    mocked.get(USAGE, body=load("usage_electric.json"), repeat=True)
    return mocked


async def test_get_accounts_sends_token_and_user_agent(client, replies):
    accounts = await client.get_accounts()
    [(url, call)] = calls(replies, "GET", "/account/api/account")
    assert dict(url.query) == {"getServiceAccountsAndMeterDetails": "true",
                               "isActiveOnly": "false", "isLegacyIncluded": "false"}
    assert call.kwargs["headers"]["Authorization"] == "Bearer tok-1"
    assert call.kwargs["headers"]["User-Agent"] == DEFAULT_USER_AGENT
    assert len(accounts) == 2 and accounts[1].billing_account == 51000000001


async def test_get_usage_sends_the_documented_parameters(client, replies, electric):
    await client.get_accounts()
    history = await client.get_usage(electric)
    [(url, _)] = calls(replies, "GET", "/billing/api/usage/usage")
    assert dict(url.query) == {
        "webId": "testuser", "billingAccount": "51000000001", "sourceDomain": "U4",
        "monthOfData": "36", "serviceAccount": "5100000011", "serviceType": "electric",
        "meterNumber": "E0000001"}
    assert str(history.latest.usage) == "400.0"


async def test_get_usage_fetches_accounts_first_when_web_id_is_unknown(client, replies, electric):
    await client.get_usage(electric)
    await client.get_usage(electric)
    assert len(calls(replies, "GET", "/account/api/account")) == 1


async def test_get_usage_honors_months(client, replies, electric):
    await client.get_usage(electric, months=12)
    [(url, _)] = calls(replies, "GET", "/billing/api/usage/usage")
    assert url.query["monthOfData"] == "12"


async def test_401_causes_one_new_sign_in_and_one_retry(client, stub_auth, mocked, load):
    mocked.get(ACCOUNTS, status=401)
    mocked.get(ACCOUNTS, body=load("accounts.json"))
    assert len(await client.get_accounts()) == 2
    assert stub_auth.invalidated == 1
    tokens = [c.kwargs["headers"]["Authorization"]
              for _, c in calls(mocked, "GET", "/account/api/account")]
    assert tokens == ["Bearer tok-1", "Bearer tok-2"]


async def test_second_401_raises_api_error(client, mocked):
    mocked.get(ACCOUNTS, status=401, repeat=True)
    with pytest.raises(ApiError) as caught:
        await client.get_accounts()
    assert caught.value.status == 401
    assert len(calls(mocked, "GET", "/account/api/account")) == 2


async def test_server_error_raises_api_error_without_query_string(client, mocked, load, electric):
    mocked.get(ACCOUNTS, body=load("accounts.json"))
    mocked.get(USAGE, status=500)
    with pytest.raises(ApiError) as caught:
        await client.get_usage(electric)
    assert (caught.value.status, caught.value.path) == (500, "/billing/api/usage/usage")
    assert "testuser" not in str(caught.value) and "51000000001" not in str(caught.value)


async def test_non_json_body_raises_parse_error(client, mocked):
    mocked.get(ACCOUNTS, body="<html>blocked</html>", content_type="text/html")
    with pytest.raises(ParseError):
        await client.get_accounts()


async def test_close_closes_only_a_session_that_the_client_created():
    async with EversourceClient("user", "pw") as owned:
        pass
    assert owned._session.closed
    async with aiohttp.ClientSession() as session:
        async with EversourceClient("user", "pw", session=session):
            pass
        assert not session.closed
