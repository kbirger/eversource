"""Config flow for the Eversource integration."""

import base64
import binascii
import logging
import re
from collections.abc import Mapping
from typing import Any

import probatio
from homeassistant.config_entries import (
    SOURCE_RECONFIGURE,
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
)
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.data_entry_flow import AbortFlow
from homeassistant.helpers import selector
from homeassistant.util import dt as dt_util

from eversource_api import (
    Account,
    CredentialsRejectedError,
    DeliverySchedule,
    EversourceClient,
    EversourceError,
    MfaRequiredError,
    ParseError,
    ServiceType,
    Town,
    UsageHistory,
    rates,
)

from . import create_client
from .const import (
    CONF_ACCOUNT,
    CONF_AREA,
    CONF_RATE_CLASS,
    CONF_TOTP_SECRET,
    CONF_TOWN_ID,
    CONF_TOWN_NAME,
    DOMAIN,
)

_LOGGER = logging.getLogger(__name__)

CONF_SEARCH = "search"
CONF_TOWN = "town"

DEFAULT_RATE_CLASS = "R1"


def clean_totp_secret(text: str | None) -> str | None:
    """Return the secret in its clean form, or None if the text is empty.

    Raises ValueError if the text is not valid base32.
    """
    if not text:
        return None
    clean = re.sub(r"[\s-]", "", text).upper().rstrip("=")
    if not clean:
        return None
    try:
        base64.b32decode(clean + "=" * (-len(clean) % 8))
    except (binascii.Error, ValueError):
        raise ValueError from None
    return clean


def _error_key(err: EversourceError) -> str:
    """Map a library error to the key of an error text."""
    if isinstance(err, CredentialsRejectedError):
        return "invalid_auth"
    if isinstance(err, MfaRequiredError):
        return "mfa_required"
    if isinstance(err, ParseError):
        return "cannot_read"
    return "cannot_connect"


def _password_selector() -> selector.TextSelector:
    return selector.TextSelector(
        selector.TextSelectorConfig(
            type=selector.TextSelectorType.PASSWORD, autocomplete="off"
        )
    )


def _select(options: list[tuple[str, str]]) -> selector.SelectSelector:
    return selector.SelectSelector(
        selector.SelectSelectorConfig(
            options=[
                selector.SelectOptionDict(value=value, label=label)
                for value, label in options
            ],
            mode=selector.SelectSelectorMode.DROPDOWN,
        )
    )


def _secret_fields() -> dict[Any, Any]:
    """The password and secret fields. They never carry a stored value."""
    return {
        probatio.Required(CONF_PASSWORD): _password_selector(),
        probatio.Optional(CONF_TOTP_SECRET): _password_selector(),
    }


class EversourceConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Eversource."""

    VERSION = 1

    def __init__(self) -> None:
        """Initialize the flow."""
        self._client: EversourceClient | None = None
        self._username = ""
        self._password = ""
        self._totp_secret: str | None = None
        self._accounts: list[Account] = []
        self._account: Account | None = None
        self._usage: UsageHistory | None = None
        self._towns: list[Town] = []
        self._town: Town | None = None
        self._schedules: list[DeliverySchedule] = []
        self._rate_class = DEFAULT_RATE_CLASS
        self._area: str | None = None

    # Shared helpers

    def _new_client(self, username: str, password: str) -> EversourceClient:
        """Make a client without a cache. A rejected password is not sent again."""
        self._client = create_client(self.hass, username, password)
        return self._client

    @property
    def _reconfiguring(self) -> bool:
        return self.source == SOURCE_RECONFIGURE

    def _read_secret(self, user_input: Mapping[str, Any]) -> tuple[str | None, bool]:
        """Return the clean secret and whether it is valid."""
        try:
            return clean_totp_secret(user_input.get(CONF_TOTP_SECRET)), True
        except ValueError:
            return None, False

    async def _load_account(self, account: Account) -> None:
        """Read the usage once. Abort if the account has no supply rate."""
        assert self._client is not None
        usage = await self._client.get_usage(account)
        if usage.supply_rate is None:
            raise AbortFlow("no_supply_rate")
        self._account, self._usage = account, usage

    async def _use_account(self, account: Account) -> str | None:
        """Choose the account. Return an error key if the usage cannot be read."""
        if not self._reconfiguring:
            await self.async_set_unique_id(str(account.billing_account))
            self._abort_if_unique_id_configured()
        try:
            await self._load_account(account)
        except EversourceError as err:
            return _error_key(err)
        return None

    # Setup: user, account

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the credentials."""
        errors: dict[str, str] = {}
        if user_input is not None:
            self._username = user_input[CONF_USERNAME].strip()
            self._password = user_input[CONF_PASSWORD]
            self._totp_secret, valid = self._read_secret(user_input)
            if not valid:
                errors["base"] = "invalid_totp_secret"
            else:
                client = self._new_client(self._username, self._password)
                try:
                    accounts = await client.get_accounts()
                except EversourceError as err:
                    errors["base"] = _error_key(err)
                else:
                    self._accounts = [
                        a
                        for a in accounts
                        if a.service_type is ServiceType.ELECTRIC and not a.is_closed
                    ]
                    if not self._accounts:
                        return self.async_abort(reason="no_electric_account")
                    if len(self._accounts) == 1:
                        if error := await self._use_account(self._accounts[0]):
                            errors["base"] = error
                        else:
                            return await self.async_step_town_search()
                    else:
                        return await self.async_step_account()

        schema = probatio.Schema(
            {
                probatio.Required(CONF_USERNAME): str,
                **_secret_fields(),
            }
        )
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(
                schema, {CONF_USERNAME: self._username}
            ),
            errors=errors,
        )

    async def async_step_account(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose one of several electric accounts."""
        errors: dict[str, str] = {}
        if user_input is not None:
            chosen = next(
                a for a in self._accounts if str(a.billing_account) == user_input[CONF_ACCOUNT]
            )
            if error := await self._use_account(chosen):
                errors["base"] = error
            else:
                return await self.async_step_town_search()
        options = [(str(a.billing_account), str(a.billing_account)) for a in self._accounts]
        return self.async_show_form(
            step_id="account",
            data_schema=probatio.Schema(
                {probatio.Required(CONF_ACCOUNT): _select(options)}
            ),
            errors=errors,
        )

    # Setup: town

    async def _ensure_account(self) -> str | None:
        """For a change of the town, read the account with the stored credentials."""
        if self._usage is not None:
            return None
        entry = self._get_reconfigure_entry()
        self._rate_class = entry.data[CONF_RATE_CLASS]
        client = self._new_client(entry.data[CONF_USERNAME], entry.data[CONF_PASSWORD])
        try:
            accounts = await client.get_accounts()
            account = next(
                (a for a in accounts if a.billing_account == entry.data[CONF_ACCOUNT]),
                None,
            )
            if account is None:
                raise AbortFlow("wrong_account")
            await self._load_account(account)
        except EversourceError as err:
            return _error_key(err)
        return None

    async def _use_town(self, town: Town) -> str | None:
        """Read the delivery rates of a town. Return an error key on failure."""
        assert self._client is not None
        try:
            schedules = await self._client.get_delivery_schedules(town.id)
        except EversourceError as err:
            return _error_key(err)
        self._town, self._schedules = town, schedules
        return None

    async def async_step_town_search(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Search for the town."""
        errors: dict[str, str] = {}
        if user_input is not None:
            if self._reconfiguring and (error := await self._ensure_account()):
                errors["base"] = error
            else:
                assert self._client is not None
                try:
                    self._towns = await self._client.find_towns(user_input[CONF_SEARCH])
                except EversourceError as err:
                    errors["base"] = _error_key(err)
                else:
                    if not self._towns:
                        errors["base"] = "no_towns"
                    elif len(self._towns) == 1:
                        if error := await self._use_town(self._towns[0]):
                            errors["base"] = error
                        else:
                            return await self.async_step_rate_class()
                    else:
                        return await self.async_step_town()
        return self.async_show_form(
            step_id="town_search",
            data_schema=self.add_suggested_values_to_schema(
                probatio.Schema({probatio.Required(CONF_SEARCH): str}), user_input
            ),
            errors=errors,
        )

    async def async_step_town(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose one of several towns."""
        errors: dict[str, str] = {}
        if user_input is not None:
            chosen = next(t for t in self._towns if t.id == user_input[CONF_TOWN])
            if error := await self._use_town(chosen):
                errors["base"] = error
            else:
                return await self.async_step_rate_class()
        return self.async_show_form(
            step_id="town",
            data_schema=probatio.Schema(
                {probatio.Required(CONF_TOWN): _select([(t.id, t.title) for t in self._towns])}
            ),
            errors=errors,
        )

    # Setup: rate class, area, result

    def _rate_classes(self) -> list[str]:
        return list(dict.fromkeys(c for s in self._schedules for c in s.rate_classes))

    def _areas(self) -> list[str]:
        schedule = rates.find_schedule(self._schedules, self._rate_class)
        return list(dict.fromkeys(c.area for c in schedule.components if c.area is not None))

    def _rate_class_form(self, errors: dict[str, str]) -> ConfigFlowResult:
        classes = self._rate_classes()
        stored = self._rate_class if self._rate_class in classes else None
        default = stored or (DEFAULT_RATE_CLASS if DEFAULT_RATE_CLASS in classes else None)
        return self.async_show_form(
            step_id="rate_class",
            data_schema=self.add_suggested_values_to_schema(
                probatio.Schema(
                    {probatio.Required(CONF_RATE_CLASS): _select([(c, c) for c in classes])}
                ),
                {CONF_RATE_CLASS: default},
            ),
            errors=errors,
        )

    async def async_step_rate_class(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose the rate class."""
        if user_input is None:
            return self._rate_class_form({})
        self._rate_class = user_input[CONF_RATE_CLASS]
        self._area = None
        if self._areas():
            return await self.async_step_area()
        return await self.async_step_result()

    async def async_step_area(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose the area, if the schedule has areas."""
        if user_input is not None:
            self._area = user_input[CONF_AREA]
            return await self.async_step_result()
        areas = self._areas()
        suggested = {CONF_AREA: self._get_reconfigure_entry().data.get(CONF_AREA)} if (
            self._reconfiguring
        ) else None
        return self.async_show_form(
            step_id="area",
            data_schema=self.add_suggested_values_to_schema(
                probatio.Schema({probatio.Required(CONF_AREA): _select([(a, a) for a in areas])}),
                suggested,
            ),
        )

    def _summarize(self, on):
        assert self._usage is not None and self._usage.supply_rate is not None
        return rates.summarize(
            rates.find_schedule(self._schedules, self._rate_class),
            rate_class=self._rate_class.upper(),
            supply_rate=self._usage.supply_rate,
            on=on,
            area=self._area,
        )

    async def async_step_result(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Compare the calculation with the last bill."""
        assert self._usage is not None
        period = self._usage.latest
        try:
            if period is None:
                self._summarize(dt_util.now().date())
                return await self.async_step_result_no_bill()
            # The season of a bill is the season of its end date.
            comparison = rates.compare_bill(period, self._summarize(period.end))
        except EversourceError:
            return self._rate_class_form({"base": "cannot_calculate"})
        return self.async_show_menu(
            step_id="result",
            menu_options=["finish", "rate_class"],
            description_placeholders={
                "expected": f"{comparison.expected:.2f}",
                "actual": f"{comparison.actual:.2f}",
                "difference": f"{comparison.difference:.2f}",
                "start": period.start.isoformat(),
                "end": period.end.isoformat(),
            },
        )

    async def async_step_result_no_bill(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show the menu for an account that has no bill yet."""
        return self.async_show_menu(
            step_id="result_no_bill", menu_options=["finish", "rate_class"]
        )

    async def async_step_finish(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Create the entry, or update the entry for a reconfiguration."""
        assert self._town is not None
        town = {
            CONF_TOWN_ID: self._town.id,
            CONF_TOWN_NAME: self._town.title,
            CONF_RATE_CLASS: self._rate_class.upper(),
            CONF_AREA: self._area,
        }
        if self._reconfiguring:
            return self.async_update_reload_and_abort(
                self._get_reconfigure_entry(), data_updates=town
            )
        assert self._account is not None
        data: dict[str, Any] = {
            CONF_USERNAME: self._username,
            CONF_PASSWORD: self._password,
            CONF_ACCOUNT: self._account.billing_account,
            **town,
        }
        if self._totp_secret:
            data[CONF_TOTP_SECRET] = self._totp_secret
        return self.async_create_entry(
            title=f"Eversource {self._account.billing_account}", data=data
        )

    # New sign-in and reconfiguration

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Start a new sign-in after the password was rejected."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the password again."""
        return await self._credentials_step("reauth_confirm", user_input)

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Offer the credentials or the town and the rate class."""
        return self.async_show_menu(
            step_id="reconfigure", menu_options=["credentials", "town_search"]
        )

    async def async_step_credentials(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change the password and the secret."""
        return await self._credentials_step("credentials", user_input)

    async def _credentials_step(
        self, step_id: str, user_input: dict[str, Any] | None
    ) -> ConfigFlowResult:
        entry: ConfigEntry = (
            self._get_reconfigure_entry() if self._reconfiguring else self._get_reauth_entry()
        )
        errors: dict[str, str] = {}
        if user_input is not None:
            secret, valid = self._read_secret(user_input)
            if not valid:
                errors["base"] = "invalid_totp_secret"
            else:
                client = self._new_client(entry.data[CONF_USERNAME], user_input[CONF_PASSWORD])
                try:
                    accounts = await client.get_accounts()
                except EversourceError as err:
                    errors["base"] = _error_key(err)
                else:
                    if all(a.billing_account != entry.data[CONF_ACCOUNT] for a in accounts):
                        return self.async_abort(reason="wrong_account")
                    updates: dict[str, Any] = {CONF_PASSWORD: user_input[CONF_PASSWORD]}
                    if secret:
                        updates[CONF_TOTP_SECRET] = secret
                    return self.async_update_reload_and_abort(entry, data_updates=updates)
        return self.async_show_form(
            step_id=step_id,
            data_schema=probatio.Schema(_secret_fields()),
            errors=errors,
            description_placeholders={"username": entry.data[CONF_USERNAME]},
        )
