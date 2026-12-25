import json
import logging
import re
import stat
import threading
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from conftest import StubAuth, calls

from eversource_api import _cache
from eversource_api import client as client_module
from eversource_api.client import EversourceClient
from eversource_api.exceptions import CredentialsRejectedError, ParseError

SITE = "https://www.eversource.com"
RATES = re.compile(r".*/electric-delivery-rates$")
SLOTTER = re.compile(r".*/segmentslotter/by-town/.*")
ACCOUNTS = re.compile(r".*/account/api/account\?.*")
USAGE = re.compile(r".*/billing/api/usage/usage\?.*")
START = datetime(2026, 12, 25, 12, tzinfo=UTC)


@pytest.fixture
def clock(monkeypatch):
    class Clock:
        now = START

    monkeypatch.setattr(client_module, "_now", lambda: Clock.now)
    return Clock


@pytest.fixture
def site(mocked, load):
    def up(page="delivery_rates_ema.html"):
        mocked.clear()
        mocked.requests.clear()
        mocked.get(ACCOUNTS, body=load("accounts.json"), repeat=True)
        mocked.get(USAGE, body=load("usage_electric.json"), repeat=True)
        mocked.get(RATES, body=load(page), repeat=True)
        mocked.get(SLOTTER, body="true", repeat=True)

    def down():
        mocked.clear()
        mocked.requests.clear()
        for url in (ACCOUNTS, USAGE, RATES, SLOTTER):
            mocked.get(url, status=503, repeat=True)

    up()
    mocked.up, mocked.down = up, down
    return mocked


async def summary(cache_dir, username="user"):
    async with EversourceClient(username, "s3cret-pw", cache_dir=cache_dir) as client:
        client._auth = StubAuth()
        electric = (await client.get_accounts())[1]
        return await client.get_rate_summary(electric, town_id="id-ma", area="Greater Boston")


def count(mocked):
    return sum(len(made) for made in mocked.requests.values())


async def test_a_second_run_within_a_day_makes_no_request(site, clock, tmp_path):
    first = await summary(tmp_path)
    site.requests.clear()
    clock.now = START + timedelta(hours=23)
    assert await summary(tmp_path) == first
    assert count(site) == 0
    assert (first.stale, first.warnings) == (False, ())


async def test_data_older_than_a_day_is_fetched_again(site, clock, tmp_path):
    await summary(tmp_path)
    site.requests.clear()
    clock.now = START + timedelta(hours=25)
    assert (await summary(tmp_path)).stale is False
    assert len(calls(site, "GET", "/billing/api/usage/usage")) == 1
    assert len(calls(site, "GET", "electric-delivery-rates")) == 2


async def test_failed_refresh_uses_old_data_and_says_so(site, clock, tmp_path, caplog):
    await summary(tmp_path)
    site.down()
    clock.now = START + timedelta(days=2)
    with caplog.at_level(logging.WARNING, logger="eversource_api"):
        result = await summary(tmp_path)
    assert result.total_rate == Decimal("0.4262500")
    assert result.stale is True
    assert len(result.warnings) == 2  # usage and delivery rates
    assert all("2026-12-25" in warning for warning in result.warnings)
    assert "delivery rates" in caplog.text and "503" in caplog.text


async def test_ended_delivery_rates_are_still_used_and_say_so(site, clock, tmp_path):
    await summary(tmp_path)
    site.down()
    clock.now = datetime(2027, 1, 2, 12, tzinfo=UTC)
    result = await summary(tmp_path)
    assert (result.delivery_rate, result.stale) == (Decimal("0.18635"), True)
    assert any("ended on 2026-12-31" in warning for warning in result.warnings)


async def test_ended_delivery_rates_are_fetched_again_within_a_day(site, clock, tmp_path):
    clock.now = datetime(2026, 12, 31, 12, tzinfo=UTC)
    await summary(tmp_path)
    site.requests.clear()
    clock.now = datetime(2027, 1, 1, 9, tzinfo=UTC)
    await summary(tmp_path)
    assert len(calls(site, "GET", "electric-delivery-rates")) == 2


async def test_a_page_without_tables_is_not_cached(site, clock, tmp_path):
    site.up(page="delivery_rates_no_town.html")
    with pytest.raises(ParseError):
        await summary(tmp_path)
    site.up()
    assert (await summary(tmp_path)).stale is False
    assert len(calls(site, "GET", "electric-delivery-rates")) == 2


async def test_a_damaged_cache_file_is_replaced(site, clock, tmp_path):
    first = await summary(tmp_path)
    for path in tmp_path.iterdir():
        path.write_text("{not json")
    assert await summary(tmp_path) == first
    for path in tmp_path.iterdir():
        json.loads(path.read_text())


async def test_cache_files_are_private_and_hold_no_secrets(site, clock, tmp_path):
    cache_dir = tmp_path / "cache"
    await summary(cache_dir)
    files = list(cache_dir.iterdir())
    assert len(files) == 3
    assert stat.S_IMODE(cache_dir.stat().st_mode) == 0o700
    for path in files:
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
        text = path.read_text()
        for secret in ("s3cret-pw", "tok-1", "greenButton", "user@"):
            assert secret not in text


async def test_another_user_does_not_get_cached_account_data(site, clock, tmp_path):
    await summary(tmp_path)
    site.requests.clear()
    await summary(tmp_path, username="someone-else")
    assert len(calls(site, "GET", "/account/api/account")) == 1


async def test_without_a_cache_directory_every_run_fetches(site, clock):
    await summary(None)
    site.requests.clear()
    await summary(None)
    assert len(calls(site, "GET", "/billing/api/usage/usage")) == 1


async def test_a_rejected_password_with_old_data_returns_it_and_reports_the_rejection(
    site, clock, tmp_path
):
    await summary(tmp_path)
    clock.now = START + timedelta(days=2)
    site.clear()
    site.post(
        "https://eversource-external.okta.com/api/v1/authn",
        status=401,
        payload={"errorCode": "E0000004"},
        repeat=True,
    )
    async with EversourceClient("user", "bad", cache_dir=tmp_path) as client:
        assert client.sign_in_rejection is None
        electric = (await client.get_accounts())[1]
        history = await client.get_usage(electric)
        assert history.stale_since is not None
        assert isinstance(client.sign_in_rejection, CredentialsRejectedError)


async def test_cache_files_are_read_and_written_off_the_event_loop(
    site, clock, tmp_path, monkeypatch
):
    threads = []
    read, write = _cache.FileCache.read, _cache.FileCache.write

    def spy_read(self, key):
        threads.append(threading.get_ident())
        return read(self, key)

    def spy_write(self, key, fetched_at, data):
        threads.append(threading.get_ident())
        return write(self, key, fetched_at, data)

    monkeypatch.setattr(_cache.FileCache, "read", spy_read)
    monkeypatch.setattr(_cache.FileCache, "write", spy_write)
    await summary(tmp_path)
    assert threads
    assert threading.get_ident() not in threads
