"""Tests for setup, unload, and removal."""

from pathlib import Path

from conftest import FakeClient, make_entry, setup_entry
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir

from custom_components.eversource import create_client
from custom_components.eversource.const import DOMAIN
from custom_components.eversource.coordinator import cache_dir


def test_the_cache_directory_is_in_the_storage_folder(hass: HomeAssistant) -> None:
    assert cache_dir(hass, "abc") == Path(hass.config.path(".storage", "eversource", "abc"))


async def test_every_client_has_its_own_session(hass: HomeAssistant) -> None:
    first = create_client(hass, "a", "b")
    second = create_client(hass, "a", "b")
    assert first._session is not second._session
    assert first._session.timeout.total == 30
    assert first._session.cookie_jar is not second._session.cookie_jar


async def test_unload_works(hass: HomeAssistant, fake_client: FakeClient) -> None:
    entry = await setup_entry(hass, make_entry(hass))
    assert entry.state is ConfigEntryState.LOADED
    await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.NOT_LOADED


async def test_removal_deletes_the_cache_and_the_issues(
    hass: HomeAssistant, fake_client: FakeClient
) -> None:
    entry = await setup_entry(hass, make_entry(hass))
    directory = cache_dir(hass, entry.entry_id)
    await hass.async_add_executor_job(lambda: directory.mkdir(parents=True))
    await hass.async_add_executor_job((directory / "usage.json").write_text, "{}")
    for name in ("mfa_required", "delivery_rates_ended"):
        ir.async_create_issue(
            hass,
            DOMAIN,
            f"{name}_{entry.entry_id}",
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key=name,
            translation_placeholders={"rate_class": "R1", "end": "2026-12-31"},
        )
    await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    assert not await hass.async_add_executor_job(directory.exists)
    registry = ir.async_get(hass)
    assert all(
        registry.async_get_issue(DOMAIN, f"{name}_{entry.entry_id}") is None
        for name in ("mfa_required", "delivery_rates_ended")
    )
