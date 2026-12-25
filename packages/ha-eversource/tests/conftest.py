"""Fixtures for the Eversource integration tests."""

import json
from collections.abc import Callable, Generator
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from homeassistant.components.recorder import Recorder

from eversource_api import EversourceError
from eversource_api._parse import parse_accounts, parse_usage
from eversource_api.models import Town
from eversource_api.tariff import parse_delivery_schedules

pytest_plugins = "pytest_homeassistant_custom_component"

FIXTURES = Path(__file__).parents[2] / "eversource-api" / "tests" / "fixtures"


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
    """Patch create_client in the flow so that it returns one fake."""
    client = FakeClient()
    with (
        patch("custom_components.eversource.config_flow.create_client", return_value=client),
        patch("custom_components.eversource.async_setup_entry", return_value=True),
    ):
        yield client
