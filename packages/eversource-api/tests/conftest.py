from pathlib import Path

import pytest
from aioresponses import aioresponses

from eversource_api.client import EversourceClient

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def load():
    def _load(name: str) -> str:
        return (FIXTURES / name).read_text(encoding="utf-8")

    return _load


class StubAuth:
    """Stands in for OktaAuth: a new token after each invalidate()."""

    rejection = None

    def __init__(self):
        self.number = 1
        self.invalidated = 0

    async def access_token(self):
        return f"tok-{self.number}"

    def invalidate(self):
        self.number += 1
        self.invalidated += 1


@pytest.fixture
def stub_auth():
    return StubAuth()


@pytest.fixture
async def client(stub_auth):
    async with EversourceClient("user", "pw") as instance:
        instance._auth = stub_auth
        yield instance


@pytest.fixture
def mocked():
    with aioresponses() as m:
        yield m


def calls(m, method, path_part):
    return [
        (url, call)
        for (verb, url), made in m.requests.items()
        if verb == method and path_part in url.path
        for call in made
    ]
