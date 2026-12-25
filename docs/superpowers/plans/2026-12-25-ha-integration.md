# Eversource Home Assistant Integration Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A Home Assistant custom component that provides Eversource rate sensors and imports billed usage and cost as statistics.

**Architecture:** One `DataUpdateCoordinator` calls the async `eversource-api` library, which caches replies on disk. Sensors read the coordinator. A separate statistics module turns billing periods into external statistics.

**Tech Stack:** Python 3.14, Home Assistant, pytest-homeassistant-custom-component, eversource-api, uv, ruff.

**Spec:** `docs/superpowers/specs/2026-12-25-ha-integration-design.md`

## Global Constraints

- Work on the branch `ha-integration`. Commit after each task. Do not push, publish, or tag.
- Do not contact Eversource or Okta. Do not read `.secrets/`. Do not touch a live Home Assistant.
- Library: `requires-python >=3.12`, version `0.2.0`. The command-line behavior does not change.
- Component: domain `eversource`, code in `custom_components/eversource/`, tests in `packages/ha-eversource/tests/`.
- No real account data in tests. Reuse the library fixtures.
- Use the APIs of the installed Home Assistant version. If you are not sure, read its source in the virtual environment. Tests must show no deprecation warning from this component.
- Lint: `ruff check .` with the root `ruff.toml`. A component must not add its own ruff table.
- Documents: short sentences, active voice, no contractions, no em-dashes, no emoji.

## Review Focus

- The oldest period leaves the 36-period window: totals continue, no negative month (Task 4).
- The password is rejected while cached data exists: a new sign-in starts and sensors keep values (Task 3).
- A billing period crosses a daylight saving change: the total stays exact (Task 4).
- The rates page loses the chosen rate class: sensors keep the last value and `stale` is true (Task 3).
- Two periods overlap or have a gap: overlaps add up, gaps have no rows (Task 4).

---

### Task 1: Library support for the integration

**Files:**
- Modify: `packages/eversource-api/src/eversource_api/{exceptions,auth,client,__init__}.py`, `pyproject.toml`, `uv.lock`, `README.md`
- Test: `packages/eversource-api/tests/{test_auth,test_client_cache}.py`, `tests/conftest.py`

**Interfaces:**
- Produces: `CredentialsRejectedError(AuthenticationError)`, exported. `OktaAuth.rejection -> AuthenticationError | None`. `EversourceClient.sign_in_rejection -> AuthenticationError | None`.

- [ ] **Step 1: Write failing tests**
  - Status 401 at `/api/v1/authn` raises `CredentialsRejectedError`, and so does the second call without a request.
  - Status `LOCKED_OUT` in a 200 reply raises `CredentialsRejectedError`.
  - `MFA_REQUIRED` raises `MfaRequiredError`, which is not a `CredentialsRejectedError`.
  - Status 503 and `aiohttp.ClientError` raise `AuthenticationError` that is not a `CredentialsRejectedError`, and `rejection` stays `None`.
  - With an old cache and a rejected password, `get_usage` returns stale data, and `client.sign_in_rejection` is a `CredentialsRejectedError`.
  - Cache access runs off the event loop thread: patch `FileCache.read` and `FileCache.write` to record `threading.get_ident()`, and assert that it differs from the test thread.
- [ ] **Step 2: Run** `uv run --directory packages/eversource-api pytest`. Expected: the new tests fail.
- [ ] **Step 3: Implement.** Use `CredentialsRejectedError` in the two `_reject` calls that use `AuthenticationError` now. Wrap `self._cache.read` and `self._cache.write` in `asyncio.to_thread` in `_cached`. Give `StubAuth` a `rejection = None` attribute. Set the version to `0.2.0`. Document the new names in the library README.
- [ ] **Step 4: Run** the tests and `uv run --project packages/eversource-api ruff check .`. Expected: all pass.
- [ ] **Step 5: Commit** `feat(api): expose rejected credentials and move cache access off the event loop`

### Task 2: Project scaffold and config flow

**Files:**
- Create: `custom_components/eversource/{__init__.py,const.py,config_flow.py,manifest.json}`, `custom_components/eversource/translations/en.json`, `hacs.json`
- Create: `packages/ha-eversource/{pyproject.toml,.python-version,uv.lock}`, `packages/ha-eversource/tests/{conftest.py,test_config_flow.py}`
- Modify: `ruff.toml`, but only to make `custom_components` first-party for import sorting

**Interfaces:**
- Produces in `const.py`: `DOMAIN = "eversource"`, `CONF_TOTP_SECRET = "totp_secret"`, `CONF_ACCOUNT = "account"`, `CONF_TOWN_ID = "town_id"`, `CONF_TOWN_NAME = "town_name"`, `CONF_RATE_CLASS = "rate_class"`, `CONF_AREA = "area"`, `UPDATE_INTERVAL = timedelta(hours=6)`.
- Entry data: `username`, `password`, `totp_secret` (optional key), `account` (int), `town_id`, `town_name`, `rate_class`, `area` (str or `None`). Unique ID: `str(account)`.
- Produces in `__init__.py`: `create_client(hass, username, password, cache_dir: Path | None = None) -> EversourceClient`, with a session from `async_create_clientsession` and a total timeout of 30 seconds. Use a separate session for each client, because the cookies must not mix with other integrations.

Decisions:
- `manifest.json`: `config_flow: true`, `dependencies: ["recorder"]`, `iot_class: "cloud_polling"`, `integration_type: "service"`, `requirements: ["eversource-api==0.2.0"]`, `version: "0.1.0"`, `codeowners: ["@kbirger"]`, documentation and issue tracker links to `https://github.com/kbirger/eversource`.
- `hacs.json`: name `Eversource`, and the minimum Home Assistant version equal to the tested release.
- The uv project uses Python 3.14, is not a package, and takes the library as an editable path source. Set the pytest `pythonpath` so that `custom_components` imports from the repository root.
- The flow keeps one client without a cache, plus the accounts, usage, and schedules, so that each is read once.
- Offer only open electric accounts. If there are none, abort with `no_electric_account`. If the usage has no supply rate, abort with `no_supply_rate`.
- Steps in order: `user`, `account`, `town_search`, `town`, `rate_class`, `area`, `result`.
- With one account, skip `account`. With one town result, skip `town`. Without areas, skip `area`. The area options are the distinct component areas.
- `result` is a menu with `finish` and `rate_class`, and the placeholders `expected`, `actual`, `difference`, `start`, `end`. If there is no billing period, use a separate menu step `result_no_bill`. The calculation is the one in `cli._rates`: summarize on `period.end`, then `rates.compare_bill`.
- Errors: `CredentialsRejectedError` to `invalid_auth`, `MfaRequiredError` to `mfa_required`, `ParseError` to `cannot_read`, other `EversourceError` to `cannot_connect`, no town to `no_towns`.
- The TOTP secret: remove spaces and hyphens, make it upper case, and accept only valid base32 (add padding before the check). Otherwise show `invalid_totp_secret`. Store the clean value. Nothing else reads it.
- `reauth_confirm`: password and optional secret, username shown as a placeholder. The account must be in the account list, otherwise abort with `wrong_account`. Then update and reload the entry.
- `reconfigure`: a menu with the steps `credentials` and `town_search`. `credentials` has the same fields and checks as `reauth_confirm`. `town_search` continues to `result`, which then updates the existing entry. The usage for `result` comes from a client with the stored credentials.
- Password and secret fields use the password selector and are never prefilled. An empty secret keeps the stored one.

- [ ] **Step 1: Write failing tests** with a fake client (patch `create_client` where the flow uses it) that returns models parsed from the library fixtures:
  - The full path creates an entry with the exact data above. With an empty secret, the data has no `totp_secret` key.
  - The secret `"jbsw y3dp-ehpk 3pxp"` is stored as `"JBSWY3DPEHPK3PXP"`. The secret `"not base32!"` shows `invalid_totp_secret` and makes no sign-in.
  - Each error in the list shows its key, and the flow then recovers and finishes.
  - A second flow for the same account aborts with `already_configured`.
  - The result menu can return to `rate_class`.
  - Reauth updates the password and keeps the stored secret. A different login aborts with `wrong_account`.
  - Reconfigure changes the rate class of the entry and adds no second entry.
  - No form contains the stored password or secret in its schema defaults or suggested values.
- [ ] **Step 2: Run** `uv run --directory packages/ha-eversource pytest`. Expected: fail.
- [ ] **Step 3: Implement** the flow and `translations/en.json` with a text for each step, field, error, and abort. The secret field says: stored for later use, not used yet, authenticator app only.
- [ ] **Step 4: Run** the tests and ruff. Expected: pass.
- [ ] **Step 5: Commit** `feat(ha): add the config flow`

### Task 3: Coordinator, sensors, and failure handling

**Files:**
- Create: `custom_components/eversource/{coordinator,sensor}.py`
- Modify: `custom_components/eversource/{__init__.py,translations/en.json}`
- Test: `packages/ha-eversource/tests/{test_coordinator,test_sensor,test_init}.py`

**Interfaces:**
- Consumes: Task 1 names, `create_client`, entry data.
- Produces: `EversourceData(summary: RateSummary, history: UsageHistory)`, a frozen dataclass. `EversourceCoordinator(hass, entry, client)`, a `DataUpdateCoordinator[EversourceData]`, stored in `entry.runtime_data`. `cache_dir(hass, entry_id) -> Path` is `.storage/eversource/<entry_id>`.

Decisions:
- An update calls `get_accounts`, `get_usage`, `get_delivery_schedules`, `rates.find_schedule`, and `rates.summarize` with today in the Home Assistant time zone. Do not call `get_rate_summary`, because it reads the usage again.
- On success, look at `client.sign_in_rejection`. For `CredentialsRejectedError`, call `entry.async_start_reauth(hass)` and still return the data. For `MfaRequiredError`, create the repair issue `mfa_required`, otherwise delete it.
- On an exception: `CredentialsRejectedError` to `ConfigEntryAuthFailed`, `MfaRequiredError` to the issue plus `UpdateFailed`, other `EversourceError` to `UpdateFailed`.
- If `effective_to` is before today, create the issue `delivery_rates_ended`. Otherwise delete it. Issue IDs include the entry ID, so that two entries do not share an issue.
- Sensors: keys, units, and float values from the spec. Rates use state class `measurement`, a suggested display precision of 5, and the attribute `stale`, which is `summary.stale or not coordinator.last_update_success`. `delivery_rates_end` has device class `date`.
- With any `coordinator.data`, `available` is true, so that a failed update keeps the last value.
- One device of type `service` for each entry. Unique IDs are `<account>_<key>`. The entity names come from translations.
- `async_remove_entry` deletes the cache directory in the executor and the two issues.

- [ ] **Step 1: Write failing tests:**
  - With the fixtures (`R1`, `Greater Boston`), the states are `0.2399`, `0.18635`, `0.42625`, and `2026-12-31`. Freeze time to 2026-12-25.
  - A supply rate of `Decimal("0.2399")` after `Decimal("0.2399000")` causes no state change event.
  - A new supply rate changes the supply and total states.
  - An `ApiError`, and a `ConfigurationError` from a missing rate class, keep the values and set `stale` to true.
  - Stale data plus a `CredentialsRejectedError` in `sign_in_rejection` starts exactly one reauth flow over two updates and keeps the values.
  - `MfaRequiredError` creates the issue and no reauth flow. A later good update deletes the issue.
  - On 2027-01-02 with the old rates the issue `delivery_rates_ended` exists, and it goes away with new rates.
  - First setup with `ApiError` gives `SETUP_RETRY`. First setup with rejected credentials gives `SETUP_ERROR` and a reauth flow.
  - Unload works, and removal deletes the cache directory.
- [ ] **Step 2: Run** the tests. Expected: fail.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the tests and ruff. Expected: pass.
- [ ] **Step 5: Commit** `feat(ha): add the coordinator and rate sensors`

### Task 4: Usage and cost statistics

**Files:**
- Create: `custom_components/eversource/statistics.py`
- Modify: `custom_components/eversource/coordinator.py`
- Test: `packages/ha-eversource/tests/test_statistics.py`

**Interfaces:**
- Consumes: `BillingPeriod`, `EversourceCoordinator`.
- Produces: `hourly_totals(periods, tz) -> dict[datetime, tuple[Decimal, Decimal]]` (UTC hour to kWh and USD, sorted, pure). `async def async_import_history(hass, account: int, history: UsageHistory) -> None`.

Decisions:
- A period covers local midnight of `start` up to local midnight of `end`. If `days` is less than 1, use the one day before `end`. Convert both ends to UTC and walk in UTC hours. Get `America/New_York` with the async helper in `homeassistant.util.dt`.
- Split each amount evenly over the hours. Overlapping periods add up. Skip a period whose unit is not `kWh` (ignore case) and log a warning.
- Read the stored hourly rows with `statistics_during_period` in the recorder executor, from 62 days before the first hour. The base is the `sum` of the last row before the first hour, or 0. Then compute the cumulative sums in `Decimal`.
- Compare `state` and `sum` with the stored rows, with a tolerance of 1e-6. Write from the first difference to the end with `async_add_external_statistics`. If there is no difference, write nothing. This keeps the recorder fast, because it writes rows one at a time.
- A corrected history can lose an hour that already has a stored row after the first hour. Write that hour with `state` 0 and the unchanged running sum.
- Metadata: `has_sum` true, no mean, names `Eversource <account> energy` and `Eversource <account> cost`, units `kWh` and `USD`, unit class `energy` for energy and none for cost.
- The coordinator calls `async_import_history` after a good update. If `history.periods` equals the periods of the last import in this run, skip the call.

- [ ] **Step 1: Write failing tests** with the `recorder_mock` fixture and `async_wait_recording_done`:
  - `hourly_totals` for 30 days has 720 hours and sums to the exact usage and charge within 1e-9.
  - A period that contains 2026-11-01 has one hour more than `days * 24`, and one that contains 2026-03-08 has one hour less. Totals stay exact.
  - Overlap adds up. A gap has no rows.
  - After an import of all fixture periods, the last sums equal the total usage and the total charge.
  - Import periods 1 to 36, then 2 to 37. The change of each period equals its usage, the last sum equals the total of all 37, and no hour has a negative change.
  - A corrected charge in a middle period gives the new total.
  - A second import of the same data calls `async_add_external_statistics` zero times.
  - One new period writes only the rows of that period.
- [ ] **Step 2: Run** the tests. Expected: fail.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the tests and ruff. Expected: pass.
- [ ] **Step 5: Commit** `feat(ha): import billed usage and cost as statistics`

### Task 5: End-to-end test and documentation

**Files:**
- Create: `packages/ha-eversource/tests/test_end_to_end.py`, `packages/ha-eversource/README.md`
- Modify: `README.md`, `docs/decisions.md`

- [ ] **Step 1: Write the test.** Start a local aiohttp server that serves the Okta steps, the account list, the usage, the slotter, and the rates page from the library fixtures. Point `eversource_api.client.BASE_URL` and the `OktaConfig` of the client at it. Set up a config entry with the real client. Assert the four sensor states and the last energy sum. Then reload the entry and assert that the server gets no new request, because the cache is fresh.
- [ ] **Step 2: Run** it. If the library fails with the aiohttp version of Home Assistant, fix the library and run its own tests again.
- [ ] **Step 3: Write the documents.**
  - Component README: install (HACS custom repository, or a copy of the folder), setup, sensors, statistics, Energy dashboard steps (add `eversource:<account>_energy` as a grid source with `eversource:<account>_cost` as the cost statistic, and remove devices that are listed as grid sources, because the bill already includes them), limits, and second-factor status.
  - An example automation: a state trigger on the supply rate sensor with `not_from` and `not_to` for `unknown` and `unavailable`. State the limit that a change found during a restart does not fire it.
  - Root README: replace "Add the Home Assistant integration" with the layout, the test commands, and the release order (publish `eversource-api` first).
  - `docs/decisions.md`: add a Home Assistant section with the decisions of the spec.
- [ ] **Step 4: Run everything:** both test suites and `ruff check .`. Expected: pass.
- [ ] **Step 5: Commit** `docs: describe the Home Assistant integration`
