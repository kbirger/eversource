"""The data coordinator for the Eversource integration."""

import logging
from dataclasses import dataclass
from pathlib import Path

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from eversource_api import (
    BillingPeriod,
    CredentialsRejectedError,
    EversourceClient,
    EversourceError,
    MfaRequiredError,
    RateSummary,
    UsageHistory,
    rates,
)

from .const import (
    CONF_ACCOUNT,
    CONF_AREA,
    CONF_RATE_CLASS,
    CONF_TOWN_ID,
    DOMAIN,
    UPDATE_INTERVAL,
)
from .statistics import async_import_history

_LOGGER = logging.getLogger(__name__)

type EversourceConfigEntry = ConfigEntry[EversourceCoordinator]


@dataclass(frozen=True)
class EversourceData:
    """The result of one update."""

    summary: RateSummary
    history: UsageHistory


def cache_dir(hass: HomeAssistant, entry_id: str) -> Path:
    """The directory of the library cache for one entry."""
    return Path(hass.config.path(".storage", DOMAIN, entry_id))


def mfa_issue_id(entry_id: str) -> str:
    return f"mfa_required_{entry_id}"


def ended_issue_id(entry_id: str) -> str:
    return f"delivery_rates_ended_{entry_id}"


class EversourceCoordinator(DataUpdateCoordinator[EversourceData]):
    """Read the usage and the delivery rates, and keep the last good values."""

    config_entry: EversourceConfigEntry

    def __init__(
        self, hass: HomeAssistant, entry: EversourceConfigEntry, client: EversourceClient
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} {entry.data[CONF_ACCOUNT]}",
            update_interval=UPDATE_INTERVAL,
        )
        self.client = client
        self.account_number: int = entry.data[CONF_ACCOUNT]
        self._imported_periods: tuple[BillingPeriod, ...] | None = None

    @property
    def stale(self) -> bool | None:
        """Whether the values are old. None if there are no values."""
        if self.data is None:
            return None
        return self.data.summary.stale or not self.last_update_success

    async def _async_update_data(self) -> EversourceData:
        data = self.config_entry.data
        try:
            accounts = await self.client.get_accounts()
            account = next((a for a in accounts if a.billing_account == self.account_number), None)
            if account is None:
                raise UpdateFailed(f"account {self.account_number} is not in the account list")
            history = await self.client.get_usage(account)
            if history.supply_rate is None:
                raise UpdateFailed("Eversource shows no supply rate")
            schedules = await self.client.get_delivery_schedules(data[CONF_TOWN_ID])
            summary = rates.summarize(
                rates.find_schedule(schedules, data[CONF_RATE_CLASS]),
                rate_class=data[CONF_RATE_CLASS].upper(),
                supply_rate=history.supply_rate,
                on=dt_util.now().date(),
                area=data.get(CONF_AREA),
                usage_stale_since=history.stale_since,
            )
        except CredentialsRejectedError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except MfaRequiredError as err:
            self._set_mfa_issue(True)
            raise UpdateFailed(str(err)) from err
        except EversourceError as err:
            raise UpdateFailed(str(err)) from err

        # Old cached data hides a rejection, so ask the client.
        if isinstance(self.client.sign_in_rejection, CredentialsRejectedError):
            self.config_entry.async_start_reauth(self.hass)
        self._set_mfa_issue(isinstance(self.client.sign_in_rejection, MfaRequiredError))
        self._set_ended_issue(summary)
        await self._import_statistics(history)
        return EversourceData(summary, history)

    async def _import_statistics(self, history: UsageHistory) -> None:
        """Import the periods, unless the last import had the same periods."""
        if history.periods == self._imported_periods:
            return
        try:
            await async_import_history(self.hass, self.account_number, history)
        except Exception:
            # A recorder problem must not stop the sensors. The next update tries again.
            _LOGGER.exception("Cannot import the statistics")
            return
        self._imported_periods = history.periods

    def _set_mfa_issue(self, active: bool) -> None:
        issue_id = mfa_issue_id(self.config_entry.entry_id)
        if not active:
            ir.async_delete_issue(self.hass, DOMAIN, issue_id)
            return
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            issue_id,
            is_fixable=False,
            severity=ir.IssueSeverity.ERROR,
            translation_key="mfa_required",
        )

    def _set_ended_issue(self, summary: RateSummary) -> None:
        issue_id = ended_issue_id(self.config_entry.entry_id)
        ended = summary.effective_to
        if ended is None or ended >= dt_util.now().date():
            ir.async_delete_issue(self.hass, DOMAIN, issue_id)
            return
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            issue_id,
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key="delivery_rates_ended",
            translation_placeholders={
                "rate_class": summary.rate_class,
                "end": ended.isoformat(),
            },
        )

    def clear_issues(self) -> None:
        """Delete both issues."""
        self._set_mfa_issue(False)
        ir.async_delete_issue(self.hass, DOMAIN, ended_issue_id(self.config_entry.entry_id))
