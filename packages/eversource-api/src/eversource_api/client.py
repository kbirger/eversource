"""The public entry point."""

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Self
from urllib.parse import quote

import aiohttp

from . import rates
from ._cache import FileCache
from ._parse import parse_accounts, parse_usage
from .auth import DEFAULT_USER_AGENT, OktaAuth
from .exceptions import (
    ApiError,
    AuthenticationError,
    ConfigurationError,
    EversourceError,
    ParseError,
)
from .models import Account, DeliverySchedule, RateSummary, Town, UsageHistory
from .tariff import parse_delivery_schedules

BASE_URL = "https://www.eversource.com"
_ACCOUNT_PATH = "/account/api/account"
_USAGE_PATH = "/billing/api/usage/usage"
_TOWN_SEARCH_PATH = "/esapi/search/towns/typeahead/"
_SLOTTER_PATH = "/esapi/personalization/regions/segmentslotter/by-town/"
RATES_PATH = (
    "/residential/account-billing/manage-bill/about-your-bill"
    "/rates-tariffs/electric-delivery-rates"
)
CACHE_LIFETIME = timedelta(hours=24)
_LOG = logging.getLogger("eversource_api")


def _now() -> datetime:
    return datetime.now(UTC)


def _current(schedules: list[DeliverySchedule]) -> bool:
    today = _now().astimezone().date()
    return all(s.effective_to is None or s.effective_to >= today for s in schedules)


class EversourceClient:
    """Read accounts, usage, and rates. Create it inside a running event loop."""

    def __init__(
        self,
        username: str,
        password: str,
        *,
        session: aiohttp.ClientSession | None = None,
        user_agent: str = DEFAULT_USER_AGENT,
        cache_dir: Path | None = None,
    ) -> None:
        self._owns_session = session is None
        self._session = session or aiohttp.ClientSession(
            timeout=aiohttp.ClientTimeout(total=30)
        )
        self._user_agent = user_agent
        self._auth = OktaAuth(self._session, username, password, user_agent=user_agent)
        self._web_id: str | None = None
        self._username = username
        self._cache = None if cache_dir is None else FileCache(cache_dir)

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *exc_info) -> None:
        await self.close()

    @property
    def sign_in_rejection(self) -> AuthenticationError | None:
        """The rejection from Okta, or None. Old cached data can hide the error."""
        return self._auth.rejection

    async def close(self) -> None:
        if self._owns_session:
            await self._session.close()

    async def _get_json(self, path: str, params: dict[str, str]) -> dict:
        """Authenticated GET. A 401 causes one new sign-in and one retry."""
        for attempt in (1, 2):
            headers = {
                "Authorization": f"Bearer {await self._auth.access_token()}",
                "User-Agent": self._user_agent,
            }
            try:
                async with self._session.get(
                    BASE_URL + path, params=params, headers=headers
                ) as response:
                    if response.status == 401 and attempt == 1:
                        self._auth.invalidate()
                        continue
                    if response.status != 200:
                        raise ApiError(response.status, path)
                    try:
                        return await response.json(content_type=None)
                    except ValueError:
                        raise ParseError(f"reply from {path} is not JSON") from None
            except (aiohttp.ClientError, TimeoutError) as err:
                raise ApiError(0, path) from err
        raise AssertionError("unreachable")

    async def _cached[T](
        self,
        key: tuple[str, ...],
        what: str,
        fetch: Callable[[], Awaitable[object]],
        parse: Callable[..., T],
        current: Callable[[T], bool] = lambda value: True,
    ) -> tuple[T, datetime | None]:
        """Return the value, and the time of the old value if a refresh failed.

        A value that is not `current` is fetched again, whatever its age. It is
        still returned if the fetch fails.
        """
        if self._cache is None:
            return parse(await fetch()), None
        old = fetched_at = None
        if entry := await asyncio.to_thread(self._cache.read, key):
            fetched_at, data = entry
            try:
                old = parse(data)
            except (EversourceError, TypeError, AttributeError):
                pass
        if (
            old is not None
            and current(old)
            and timedelta(0) <= _now() - fetched_at < CACHE_LIFETIME
        ):
            return old, None
        try:
            data = await fetch()
            value = parse(data)
        except EversourceError as err:
            if old is None:
                raise
            _LOG.warning(
                "cannot refresh %s (%s). Using the copy from %s",
                what, err, fetched_at.isoformat(timespec="minutes"),
            )
            return old, fetched_at
        # Store only data that parsed, so a bad reply is never kept.
        await asyncio.to_thread(self._cache.write, key, _now(), data)
        return value, None

    async def get_accounts(self) -> list[Account]:
        async def fetch() -> dict:
            return await self._get_json(
                _ACCOUNT_PATH,
                {
                    "getServiceAccountsAndMeterDetails": "true",
                    "isActiveOnly": "false",
                    "isLegacyIncluded": "false",
                },
            )

        (self._web_id, accounts), stale_since = await self._cached(
            ("accounts", self._username), "the account list", fetch, parse_accounts
        )
        return [replace(a, stale_since=stale_since) for a in accounts]

    async def get_usage(self, account: Account, *, months: int = 36) -> UsageHistory:
        if self._web_id is None:
            await self.get_accounts()
        params = {
            "webId": self._web_id,
            "billingAccount": str(account.billing_account),
            "sourceDomain": account.source_domain,
            "monthOfData": str(months),
        }
        if account.meters:
            meter = next((m for m in account.meters if m.meter_number), account.meters[0])
            optional = {
                "serviceAccount": meter.service_account_id,
                "serviceType": account.service_type.value,
                "meterNumber": meter.meter_number,
            }
            params |= {key: value for key, value in optional.items() if value}

        async def fetch() -> dict:
            payload = await self._get_json(_USAGE_PATH, params)
            # Keep only what the parser reads. The rest holds download keys.
            wanted = ("billingAccountIdentifier", "standardServiceRate", "usageDetails")
            with_keys = isinstance(payload, dict)
            return {k: payload[k] for k in wanted if k in payload} if with_keys else payload

        key = ("usage", self._username, str(account.billing_account), str(months))
        history, stale_since = await self._cached(key, "the usage history", fetch, parse_usage)
        return replace(history, stale_since=stale_since)

    async def _get_public(
        self,
        session: aiohttp.ClientSession,
        path: str,
        headers: dict[str, str] | None = None,
    ) -> tuple[str, dict[str, str]]:
        """GET without a token. Return the body and the raw reply cookies."""
        try:
            async with session.get(
                BASE_URL + path,
                headers={"User-Agent": self._user_agent} | (headers or {}),
            ) as response:
                if response.status != 200:
                    raise ApiError(response.status, path.partition("?")[0])
                cookies = {}
                for reply in (*response.history, response):
                    for header in reply.headers.getall("Set-Cookie", []):
                        name, _, value = header.partition(";")[0].partition("=")
                        cookies[name.strip()] = value.strip()
                return await response.text(), cookies
        except (aiohttp.ClientError, TimeoutError) as err:
            raise ApiError(0, path.partition("?")[0]) from err

    async def find_towns(self, text: str) -> list[Town]:
        path = f"{_TOWN_SEARCH_PATH}{quote(text, safe='')}?max=50"
        body, _ = await self._get_public(
            self._session, path, headers={"Content-Type": "application/json"}
        )
        try:
            return [Town(str(i["Id"]), str(i["Title"])) for i in json.loads(body)]
        except (ValueError, KeyError, TypeError):
            raise ParseError("town search returned an unreadable reply") from None

    async def get_delivery_schedules(self, town_id: str) -> list[DeliverySchedule]:
        """Delivery rates for the region of a town. Needs no sign-in."""
        schedules, stale_since = await self._cached(
            ("rates", town_id),
            "the delivery rates",
            lambda: self._fetch_rates_page(town_id),
            parse_delivery_schedules,
            current=_current,
        )
        return [replace(s, stale_since=stale_since) for s in schedules]

    async def _fetch_rates_page(self, town_id: str) -> str:
        # Use no cookie jar, so that only the cookies chosen here are sent.
        async with aiohttp.ClientSession(
            connector=self._session.connector,
            connector_owner=False,
            cookie_jar=aiohttp.DummyCookieJar(),
            timeout=self._session.timeout,
            trust_env=self._session.trust_env,
        ) as session:
            _, cookies = await self._get_public(session, RATES_PATH)

            def cookie_header() -> dict[str, str]:
                return {"Cookie": "; ".join(f"{k}={v}" for k, v in cookies.items())}

            body, received = await self._get_public(
                session, _SLOTTER_PATH + quote(town_id, safe=""), cookie_header()
            )
            cookies |= received
            if body.strip() != "true":
                raise ConfigurationError(f"the site did not accept the town ID {town_id!r}")
            # With .SEGMENT the site serves a stored copy of the page, which can
            # be the one with no town selected. Without it the page is built new
            # from the .PERSONALIZATION cookie.
            cookies.pop(".SEGMENT", None)
            page, _ = await self._get_public(session, RATES_PATH, cookie_header())
        return page

    async def get_rate_summary(
        self,
        account: Account,
        *,
        town_id: str,
        rate_class: str = "R1",
        area: str | None = None,
        on: date | None = None,
    ) -> RateSummary:
        """Supply plus delivery rate. The assistance discount is not applied."""
        history = await self.get_usage(account)
        supply_rate = history.supply_rate
        if supply_rate is None:
            raise ConfigurationError(
                f"the {account.service_type} account has no supply rate"
            )
        schedules = await self.get_delivery_schedules(town_id)
        return rates.summarize(
            rates.find_schedule(schedules, rate_class),
            rate_class=rate_class.upper(),
            supply_rate=supply_rate,
            on=on or _now().astimezone().date(),
            area=area,
            usage_stale_since=history.stale_since,
        )
