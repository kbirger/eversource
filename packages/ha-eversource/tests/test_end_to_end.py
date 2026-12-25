"""Run the real library against a local server, with the aiohttp that Home Assistant uses."""

import json
from collections.abc import AsyncGenerator
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from urllib.parse import quote

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer
from conftest import FIXTURES, make_entry, sensor_id, setup_entry
from freezegun.api import FrozenDateTimeFactory
from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.statistics import statistics_during_period
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.components.recorder.common import (
    async_wait_recording_done,
)

from custom_components.eversource.coordinator import cache_dir
from eversource_api import auth as auth_module
from eversource_api import client as client_module
from eversource_api.auth import OktaConfig

ENERGY = "eversource:51000000001_energy"
COST = "eversource:51000000001_cost"


class FakeEversource:
    """The Okta steps and the site, built from the library fixtures."""

    def __init__(self) -> None:
        self.requests: list[str] = []
        self.server: TestServer | None = None
        self.app = web.Application(middlewares=[self._record])
        self.app.router.add_post("/api/v1/authn", self._authn)
        self.app.router.add_get("/oauth2/test/v1/authorize", self._authorize)
        self.app.router.add_post("/oauth2/test/v1/token", self._token)
        self.app.router.add_get("/account/api/account", self._file("accounts.json", "json"))
        self.app.router.add_get("/billing/api/usage/usage", self._file("usage_electric.json", "json"))
        self.app.router.add_get(client_module.RATES_PATH, self._rates)
        self.app.router.add_get("/esapi/personalization/regions/segmentslotter/by-town/{id}", self._slotter)

    @web.middleware
    async def _record(self, request: web.Request, handler):
        self.requests.append(f"{request.method} {request.path}")
        return await handler(request)

    def _file(self, name: str, kind: str):
        async def handler(request: web.Request) -> web.Response:
            return web.Response(
                text=(FIXTURES / name).read_text(encoding="utf-8"),
                content_type="application/json" if kind == "json" else "text/html",
            )

        return handler

    async def _authn(self, request: web.Request) -> web.Response:
        body = await request.json()
        assert body["password"] == "s3cret-pw"
        return web.json_response({"status": "SUCCESS", "sessionToken": "st-1"})

    async def _authorize(self, request: web.Request) -> web.Response:
        assert request.query["sessionToken"] == "st-1"
        raise web.HTTPFound(f"{request.query['redirect_uri']}?code=code-1&state=x")

    async def _token(self, request: web.Request) -> web.Response:
        form = await request.post()
        assert form["code"] == "code-1"
        return web.json_response({"access_token": "tok-1", "expires_in": 3600})

    async def _rates(self, request: web.Request) -> web.Response:
        # The site sets a cookie on the first visit. It serves the page for a town after the slotter.
        response = web.Response(
            text=(FIXTURES / "delivery_rates_ema.html").read_text(encoding="utf-8"),
            content_type="text/html",
        )
        response.set_cookie(".PERSONALIZATION", "x")
        return response

    async def _slotter(self, request: web.Request) -> web.Response:
        assert request.match_info["id"] == quote("id-ma", safe="")
        return web.Response(text="true")


@pytest.fixture
async def site(socket_enabled: None, monkeypatch: pytest.MonkeyPatch) -> AsyncGenerator[FakeEversource]:
    fake = FakeEversource()
    server = TestServer(fake.app, host="127.0.0.1")
    await server.start_server()
    fake.server = server
    base = str(server.make_url("")).rstrip("/")
    config = OktaConfig(
        host=base,
        issuer=f"{base}/oauth2/test",
        redirect_uri=f"{base}/security/account/Login",
    )
    monkeypatch.setattr(client_module, "BASE_URL", base)
    monkeypatch.setattr(client_module, "OktaAuth", partial(auth_module.OktaAuth, config=config))
    yield fake
    await server.close()


@pytest.fixture(autouse=True)
def config_dir(hass: HomeAssistant, tmp_path: Path) -> None:
    """Keep the library cache out of the shared test configuration folder."""
    hass.config.config_dir = str(tmp_path)


async def test_the_real_library_fills_the_sensors_and_the_cache_serves_a_reload(
    hass: HomeAssistant, site: FakeEversource, freezer: FrozenDateTimeFactory
) -> None:
    freezer.move_to("2026-12-25 17:00:00+00:00")
    entry = await setup_entry(hass, make_entry(hass))
    assert entry.state is ConfigEntryState.LOADED
    assert hass.states.get(sensor_id(hass, "supply_rate")).state == "0.2399"
    assert hass.states.get(sensor_id(hass, "delivery_rate")).state == "0.18635"
    assert hass.states.get(sensor_id(hass, "total_rate")).state == "0.42625"
    assert hass.states.get(sensor_id(hass, "delivery_rates_end")).state == "2026-12-31"
    assert "POST /api/v1/authn" in site.requests

    await async_wait_recording_done(hass)
    usage = json.loads((FIXTURES / "usage_electric.json").read_text())["usageDetails"]
    for statistic_id, field in ((ENERGY, "usageConsumption"), (COST, "usageCharge")):
        rows = await get_instance(hass).async_add_executor_job(
            statistics_during_period,
            hass,
            datetime(2000, 1, 1, tzinfo=UTC),
            None,
            {statistic_id},
            "hour",
            None,
            {"sum"},
        )
        assert rows[statistic_id][-1]["sum"] == pytest.approx(
            sum(item[field] for item in usage), abs=1e-6
        )

    assert await hass.async_add_executor_job(cache_dir(hass, entry.entry_id).exists)
    site.requests.clear()
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    assert site.requests == []
    assert hass.states.get(sensor_id(hass, "total_rate")).state == "0.42625"
