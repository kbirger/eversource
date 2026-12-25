"""Which cookies reach the rates page decides what the site returns.

With the .SEGMENT cookie the site serves a stored copy of the page, and that copy
can be the one with no town selected. aioresponses cannot show the bytes on the
wire, so these tests use a server on the loopback address.
"""

import aiohttp
import pytest
from aiohttp import web
from yarl import URL

from eversource_api import client as client_module
from eversource_api.client import RATES_PATH, EversourceClient

# Same shape as the real cookies: two hold raw JSON.
COOKIES = {
    ".REGION": '{"ZipCode":"02108","OperatingCompanyCodes":["NSTAR Electric"],"Root":null}',
    ".SEGMENT": "ema",
    ".PERSONALIZATION": '{"TownName":"Boston","PersonalizationKey":"ema"}',
}


@pytest.fixture
async def site(monkeypatch, load):
    async def page(request):
        sent = request.headers.get("Cookie", "")
        selected = f".PERSONALIZATION={COOKIES['.PERSONALIZATION']}" in sent
        selected = selected and ".SEGMENT=" not in sent  # else: the stored empty copy
        name = "delivery_rates_ema.html" if selected else "delivery_rates_no_town.html"
        return web.Response(text=load(name), content_type="text/html")

    async def slotter(request):
        response = web.Response(text="true")
        for name, value in COOKIES.items():
            response.headers.add("Set-Cookie", f"{name}={value}; path=/; HttpOnly")
        return response

    app = web.Application()
    app.add_routes([
        web.get(RATES_PATH, page),
        web.get("/esapi/personalization/regions/segmentslotter/by-town/{id}", slotter),
    ])
    runner = web.AppRunner(app)
    await runner.setup()
    listener = web.TCPSite(runner, "127.0.0.1", 0)
    await listener.start()
    host, port = runner.addresses[0][:2]
    monkeypatch.setattr(client_module, "BASE_URL", f"http://{host}:{port}")
    yield
    await runner.cleanup()


async def test_rates_page_is_requested_without_the_segment_cookie(site):
    async with EversourceClient("user", "pw") as client:
        assert len(await client.get_delivery_schedules("id-ma")) == 3
        assert len(await client.get_delivery_schedules("id-ma")) == 3


async def test_segment_cookie_in_a_shared_session_is_not_sent(site):
    jar = aiohttp.CookieJar(unsafe=True)
    async with aiohttp.ClientSession(cookie_jar=jar) as session:
        jar.update_cookies({".SEGMENT": "ema"}, URL(client_module.BASE_URL))
        client = EversourceClient("user", "pw", session=session)
        assert len(await client.get_delivery_schedules("id-ma")) == 3
