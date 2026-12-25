"""The Eversource integration."""

import shutil
from pathlib import Path

import aiohttp
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME, Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.aiohttp_client import async_create_clientsession

from eversource_api import EversourceClient

from .const import DOMAIN
from .coordinator import (
    EversourceConfigEntry,
    EversourceCoordinator,
    cache_dir,
    ended_issue_id,
    mfa_issue_id,
)

PLATFORMS = [Platform.BINARY_SENSOR, Platform.SENSOR]

_TIMEOUT = aiohttp.ClientTimeout(total=30)


def create_client(
    hass: HomeAssistant,
    username: str,
    password: str,
    cache_dir: Path | None = None,
) -> EversourceClient:
    """Create a client with its own session.

    Each client needs its own session, because the cookies of the Eversource
    site must not mix with the cookies of other integrations.
    """
    session = async_create_clientsession(hass, timeout=_TIMEOUT)
    return EversourceClient(username, password, session=session, cache_dir=cache_dir)


async def async_setup_entry(hass: HomeAssistant, entry: EversourceConfigEntry) -> bool:
    """Set up one account."""
    client = create_client(
        hass,
        entry.data[CONF_USERNAME],
        entry.data[CONF_PASSWORD],
        cache_dir(hass, entry.entry_id),
    )
    coordinator = EversourceCoordinator(hass, entry, client)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: EversourceConfigEntry) -> bool:
    """Unload one account."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Delete the cache and the issues. The statistics stay."""
    ir.async_delete_issue(hass, DOMAIN, mfa_issue_id(entry.entry_id))
    ir.async_delete_issue(hass, DOMAIN, ended_issue_id(entry.entry_id))
    directory = cache_dir(hass, entry.entry_id)
    await hass.async_add_executor_job(shutil.rmtree, directory, True)
