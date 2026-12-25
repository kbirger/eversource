"""Fixtures for the Eversource integration tests."""

import json
import logging
from collections.abc import Callable, Generator
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from homeassistant.components.recorder import Recorder
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from eversource_api import EversourceError
from eversource_api._parse import parse_accounts, parse_usage
from eversource_api.models import Town
from eversource_api.tariff import parse_delivery_schedules

pytest_plugins = "pytest_homeassistant_custom_component"

FIXTURES = Path(__file__).parents[2] / "eversource-api" / "tests" / "fixtures"


@pytest.fixture(autouse=True)
def quiet_sql() -> None:
    """The test plugin logs every SQL statement. That is very slow for 26000 rows."""
    logging.getLogger("sqlalchemy.engine").setLevel(logging.WARNING)


@pytest.fixture(autouse=True)
def setup_home_assistant(recorder_mock: Recorder, enable_custom_integrations: None) -> None:
    """Start the recorder before hass, because the integration depends on it."""


@pytest.fixture
def load() -> Callable[[str], str]:
    """Read a fixture of the library."""
    return lambda name: (FIXTURES / name).read_text(encoding="utf-8")


class FakeClient:
    """Stands in for EversourceClient. It returns models from the library fixtures."""

    def __init__(self) -> None:
        _, self.accounts = parse_accounts(json.loads((FIXTURES / "accounts.json").read_text()))
        self.usage = parse_usage(json.loads((FIXTURES / "usage_electric.json").read_text()))
        self.schedules = parse_delivery_schedules(
            (FIXTURES / "delivery_rates_ema.html").read_text()
        )
        self.towns = [Town("id-ma", "Boston, MA")]
        # Method name to a list of errors. Each call takes the first error.
        self.errors: dict[str, list[EversourceError]] = {}
        self.sign_in_rejection: EversourceError | None = None
        self.calls: list[str] = []

    def _call(self, name: str) -> None:
        self.calls.append(name)
        if self.errors.get(name):
            raise self.errors[name].pop(0)

    async def get_accounts(self) -> list:
        self._call("get_accounts")
        return self.accounts

    async def get_usage(self, account: Any, *, months: int = 36) -> Any:
        self._call("get_usage")
        return self.usage

    async def find_towns(self, text: str) -> list[Town]:
        self._call("find_towns")
        return self.towns

    async def get_delivery_schedules(self, town_id: str) -> list:
        self._call("get_delivery_schedules")
        return self.schedules


@pytest.fixture
def fake_client() -> Generator[FakeClient]:
    """Patch create_client in the integration and in the flow with one fake."""
    client = FakeClient()
    with (
        patch("custom_components.eversource.config_flow.create_client", return_value=client),
        patch("custom_components.eversource.create_client", return_value=client),
        # A full import writes 50000 rows, which takes about 20 seconds.
        # Only the statistics tests import for real.
        patch("custom_components.eversource.coordinator.async_import_history"),
    ):
        yield client


@pytest.fixture
def no_setup() -> Generator[None]:
    """Do not set up the entries that a flow creates."""
    with patch("custom_components.eversource.async_setup_entry", return_value=True):
        yield


ENTRY_DATA = {
    "username": "me@example.com",
    "password": "s3cret-pw",
    "totp_secret": "JBSWY3DPEHPK3PXP",
    "account": 51000000001,
    "town_id": "id-ma",
    "town_name": "Boston, MA",
    "rate_class": "R1",
    "area": "Greater Boston",
}


def make_entry(hass: HomeAssistant, **changes: Any) -> MockConfigEntry:
    """Add an entry for the account of the fixtures."""
    entry = MockConfigEntry(
        domain="eversource",
        unique_id="51000000001",
        title="Eversource 51000000001",
        data=ENTRY_DATA | changes,
    )
    entry.add_to_hass(hass)
    return entry


async def setup_entry(hass: HomeAssistant, entry: MockConfigEntry) -> MockConfigEntry:
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


def sensor_id(hass: HomeAssistant, key: str) -> str:
    """The entity ID of a sensor of the fixture account."""
    entity_id = er.async_get(hass).async_get_entity_id("sensor", "eversource", f"51000000001_{key}")
    assert entity_id is not None
    return entity_id
