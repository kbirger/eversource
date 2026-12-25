"""The Eversource integration."""

from pathlib import Path

import aiohttp
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_create_clientsession

from eversource_api import EversourceClient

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


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up an entry. Task 3 adds the coordinator and the sensors."""
    return True
