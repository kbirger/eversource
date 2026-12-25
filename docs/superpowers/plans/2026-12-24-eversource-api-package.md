# Eversource API Package Implementation Plan

> **Historical document.** The work is complete. Later changes are in [decisions.md](../../decisions.md).
> The package is now in `packages/eversource-api/`.

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build an async Python package that signs in to Eversource, reads billing-period usage, and reports the total electricity rate (supply plus delivery).

**Architecture:** One package, `eversource_api`, with four layers. Pure code (models, JSON parsers, HTML tariff parser, rate arithmetic) has no network access. `OktaAuth` gets an access token. `EversourceClient` calls the JSON endpoints with that token and fetches the public delivery rates page. A small command-line tool prints JSON.

**Tech Stack:** Python 3.12, aiohttp, beautifulsoup4, hatchling, uv, pytest, pytest-asyncio, aioresponses, ruff.

**Spec:** `docs/findings.md`. It records every endpoint, parameter, field, and page structure that this plan uses. Read it before you start a task.

## Global Constraints

- Python floor: `>=3.12`.
- Runtime dependencies: `aiohttp>=3.9` and `beautifulsoup4>=4.12` only.
- Distribution name `eversource-api`. Import name `eversource_api`. Source layout `src/eversource_api/`.
- All I/O is async. Pure functions do no I/O.
- Money, rates, and usage are `decimal.Decimal`. Convert JSON numbers with `Decimal(str(value))`. Never use `float` arithmetic.
- Round dollar amounts to cents with `ROUND_HALF_UP`.
- Every request to `www.eversource.com` sends the `User-Agent` value in `DEFAULT_USER_AGENT`.
- Never log or print the password, the session token, the access token, or cookies.
- Tests never contact the network. Mock HTTP with `aioresponses`.
- Fixtures in `tests/fixtures/` already exist. They contain fake account numbers. Do not replace them with live responses.
- `.secrets/` holds real credentials. It must be in `.gitignore` before the first commit.
- Every exception that the package raises on purpose is a subclass of `EversourceError`.

## Design Decisions

These are decisions of the plan author, not of the findings file.

- The JSON endpoints accept the access token alone, so the package does not create a site cookie session.
- Total rate = supply rate + sum of the per-kWh delivery components. The fixed customer charge is a separate value.
- The supply rate comes from `standardServiceRate` in the usage response.
- The account endpoints do not return the rate class or the energy efficiency area. The caller supplies them.
- The assistance discount of 42% for R2, R2HP, and R4 is not applied. The README states this limit.
- Summer is months 5 through 10. Winter is months 11 through 4. The season of a billing period is the season of its end date.

## Out of Scope

- The Home Assistant integration and the Grafana path.
- The supplier page (`/cg/customer/supplier`), the site cookie session, and the Basic Service comparison rate.
- Green Button file download. The files have the same data as the usage endpoint.
- Bill PDF, Opower, gas delivery rates, and regions other than Eastern Massachusetts.
- Sign-in with a second factor. The package reports this case with a clear error.

## File Structure

| File | Responsibility |
|---|---|
| `pyproject.toml` | Build, dependencies, tool configuration, console script |
| `.gitignore` | Excludes `.secrets/`, `.venv/`, caches |
| `src/eversource_api/__init__.py` | Public exports |
| `src/eversource_api/exceptions.py` | Exception classes |
| `src/eversource_api/models.py` | Frozen dataclasses |
| `src/eversource_api/_parse.py` | JSON to models for accounts and usage |
| `src/eversource_api/rates.py` | Rate arithmetic and bill comparison |
| `src/eversource_api/tariff.py` | Delivery rates page parser |
| `src/eversource_api/auth.py` | Okta token flow |
| `src/eversource_api/client.py` | `EversourceClient`, the public entry point |
| `src/eversource_api/cli.py` | Command-line tool |
| `tests/fixtures/accounts.json` | Account list response. Gas first, electric second |
| `tests/fixtures/usage_electric.json` | 36 electric periods. Supply rate `0.2399000` |
| `tests/fixtures/usage_gas.json` | 36 gas periods. Supply rate `null` |
| `tests/fixtures/delivery_rates_ema.html` | Rates page for Eastern Massachusetts. Three tables |
| `tests/fixtures/delivery_rates_no_town.html` | Rates page with no town selected. No tables |
| `README.md` | Usage, limits, and the unofficial status |

## Review Focus

1. The account enrolls a second factor. Okta returns `MFA_REQUIRED`. A person expects one clear error, not a retry loop. Test in Task 5.
2. The password is wrong. A person expects exactly one sign-in attempt, because repeated attempts lock the account. Test in Task 5.
3. Eversource changes the rates page, or the town cookie is not applied. A person expects an error, not a delivery rate of zero. Tests in Task 4 and Task 7.
4. A billing period has zero usage, for example a vacant month. A person expects no crash and no rate for that period. Test in Task 1.
5. The access token expires in a long process. A person expects a silent new sign-in and one retry. Test in Task 6.

---

### Task 1: Project scaffold, exceptions, and models

**Files:**
- Create: `pyproject.toml`, `.gitignore`, `src/eversource_api/__init__.py`, `src/eversource_api/exceptions.py`, `src/eversource_api/models.py`
- Test: `tests/test_models.py`

**Interfaces:**
- Consumes: nothing.
- Produces:

```python
# exceptions.py
class EversourceError(Exception): ...
class AuthenticationError(EversourceError): ...
class MfaRequiredError(AuthenticationError): ...
class ApiError(EversourceError):
    def __init__(self, status: int, path: str) -> None  # attributes: status, path
class ParseError(EversourceError): ...
class ConfigurationError(EversourceError): ...

# models.py  (all @dataclass(frozen=True, slots=True))
class ServiceType(StrEnum): ELECTRIC = "electric"; GAS = "gas"
class Meter:            service_account_id: str; meter_number: str; meter_type: str
class Account:          billing_account: int; service_type: ServiceType; source_domain: str
                        company_code: str; status: str; is_closed: bool; is_residential: bool
                        has_smart_meter: bool; meters: tuple[Meter, ...]
class BillingPeriod:    start: date; end: date; days: int; usage: Decimal; unit: str
                        charge: Decimal; average_temperature: Decimal | None
                        @property average_rate -> Decimal | None
class UsageHistory:     billing_account: int; periods: tuple[BillingPeriod, ...]
                        supply_rate: Decimal | None
                        @property latest -> BillingPeriod | None
class Town:             id: str; title: str
class DeliveryComponent: name: str; rate: Decimal; unit: Literal["month", "kWh"]
                        season: Literal["summer", "winter"] | None; area: str | None
class DeliverySchedule: title: str; rate_classes: tuple[str, ...]
                        effective_from: date | None; effective_to: date | None
                        components: tuple[DeliveryComponent, ...]
class RateSummary:      rate_class: str; supply_rate: Decimal; delivery_rate: Decimal
                        total_rate: Decimal; fixed_monthly: Decimal
                        effective_from: date | None; effective_to: date | None
class BillComparison:   period: BillingPeriod; expected: Decimal; actual: Decimal
                        difference: Decimal
```

- [ ] **Step 1: Create the repository and the project files**

Run `git init` in `/root/claude/projects/eversource`.

Write `.gitignore` with these lines: `.secrets/`, `.venv/`, `__pycache__/`, `*.egg-info/`, `.pytest_cache/`, `.ruff_cache/`, `dist/`.

Write `pyproject.toml` with:
- build backend `hatchling`
- `name = "eversource-api"`, `version = "0.1.0"`, `requires-python = ">=3.12"`
- `dependencies = ["aiohttp>=3.9", "beautifulsoup4>=4.12"]`
- dependency group `dev = ["pytest>=8", "pytest-asyncio>=0.23", "aioresponses>=0.7.6", "ruff>=0.6"]`
- `[project.scripts] eversource-api = "eversource_api.cli:main"`
- `[tool.pytest.ini_options] asyncio_mode = "auto"`, `testpaths = ["tests"]`
- `[tool.hatch.build.targets.wheel] packages = ["src/eversource_api"]`

Run: `uv sync`
Expected: the command exits with code 0 and creates `.venv/`.

Run: `git status --short`
Expected: the output does not list `.secrets/`.

- [ ] **Step 2: Write the failing tests**

```python
# tests/test_models.py
from datetime import date
from decimal import Decimal
from eversource_api.models import BillingPeriod, UsageHistory
from eversource_api import exceptions as exc

def period(usage: str, charge: str, end: date = date(2026, 12, 15)) -> BillingPeriod:
    return BillingPeriod(start=date(2026, 11, 15), end=end, days=30, usage=Decimal(usage),
                         unit="KWH", charge=Decimal(charge), average_temperature=Decimal("42"))

def test_average_rate_divides_charge_by_usage():
    assert period("500", "200.00").average_rate == Decimal("0.4")

def test_average_rate_is_none_for_zero_usage():
    assert period("0", "10.00").average_rate is None

def test_latest_is_last_period_and_none_for_empty_history():
    older = period("1", "1", end=date(2026, 11, 15))
    newer = period("2", "2", end=date(2026, 12, 15))
    assert UsageHistory(1, (older, newer), None).latest is newer
    assert UsageHistory(1, (), None).latest is None

def test_exception_hierarchy():
    for cls in (exc.AuthenticationError, exc.ApiError, exc.ParseError, exc.ConfigurationError):
        assert issubclass(cls, exc.EversourceError)
    assert issubclass(exc.MfaRequiredError, exc.AuthenticationError)
    err = exc.ApiError(503, "/billing/api/usage/usage")
    assert (err.status, err.path) == (503, "/billing/api/usage/usage")
```

- [ ] **Step 3: Run the tests and make sure that they fail**

Run: `uv run pytest tests/test_models.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'eversource_api.models'`.

- [ ] **Step 4: Implement `exceptions.py` and `models.py` with the interfaces above**

`ApiError.__str__` gives the status and the path. It never includes a query string.
`__init__.py` exports every exception and every model.

- [ ] **Step 5: Run the tests and make sure that they pass**

Run: `uv run pytest tests/test_models.py -v && uv run ruff check .`
Expected: 4 passed. Ruff reports no errors.

- [ ] **Step 6: Commit**

```bash
git add .gitignore pyproject.toml uv.lock src tests docs
git commit -m "feat: project scaffold, exceptions, and models"
```

---

### Task 2: JSON parsers for accounts and usage

**Files:**
- Create: `src/eversource_api/_parse.py`
- Test: `tests/test_parse.py`, `tests/conftest.py`

**Interfaces:**
- Consumes: models and `ParseError` from Task 1.
- Produces:

```python
def parse_accounts(payload: dict) -> tuple[str, list[Account]]   # returns (web_id, accounts)
def parse_usage(payload: dict) -> UsageHistory
```

- [ ] **Step 1: Write the failing tests**

`tests/conftest.py` provides one fixture: `load(name: str) -> str` returns the text of `tests/fixtures/<name>`.

```python
# tests/test_parse.py
import json
from datetime import date
from decimal import Decimal
import pytest
from eversource_api._parse import parse_accounts, parse_usage
from eversource_api.exceptions import ParseError
from eversource_api.models import ServiceType

def test_parse_accounts(load):
    web_id, accounts = parse_accounts(json.loads(load("accounts.json")))
    assert web_id == "testuser"
    gas, electric = accounts
    assert (electric.billing_account, electric.service_type) == (51000000001, ServiceType.ELECTRIC)
    assert (electric.source_domain, electric.company_code, electric.status) == ("U4", "ME21", "A")
    assert (electric.is_closed, electric.is_residential, electric.has_smart_meter) == (False, True, False)
    assert [m.meter_number for m in electric.meters] == ["E0000001", "E0000009"]
    assert electric.meters[0].service_account_id == "5100000011"
    assert gas.service_type is ServiceType.GAS and gas.source_domain == "U1"

def test_parse_usage_electric(load):
    history = parse_usage(json.loads(load("usage_electric.json")))
    assert history.billing_account == 51000000001
    assert history.supply_rate == Decimal("0.2399000")
    assert len(history.periods) == 36
    assert [p.end for p in history.periods] == sorted(p.end for p in history.periods)
    last = history.latest
    assert (last.start, last.end, last.days) == (date(2026, 11, 15), date(2026, 12, 15), 30)
    assert (last.usage, last.unit, last.charge) == (Decimal("400.0"), "KWH", Decimal("180.5"))
    assert last.average_temperature == Decimal("40.0")

def test_parse_usage_gas_has_no_supply_rate(load):
    history = parse_usage(json.loads(load("usage_gas.json")))
    assert history.supply_rate is None
    assert history.latest.unit == "Therms" and history.latest.usage == Decimal("50.0")

def test_parse_usage_ignores_usage_start_date(load):
    payload = json.loads(load("usage_electric.json"))
    assert payload["usageDetails"][-1]["usageStartDate"].startswith("2026-12-20")
    assert parse_usage(payload).latest.start == date(2026, 11, 15)

@pytest.mark.parametrize("payload", [{}, {"usageDetails": None}, {"accountSwitcherItems": [{}]}])
def test_malformed_payload_raises_parse_error(payload):
    with pytest.raises(ParseError):
        parse_usage(payload) if "accountSwitcherItems" not in payload else parse_accounts(payload)
```

- [ ] **Step 2: Run the tests and make sure that they fail**

Run: `uv run pytest tests/test_parse.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'eversource_api._parse'`.

- [ ] **Step 3: Implement `parse_accounts` and `parse_usage` in `src/eversource_api/_parse.py`**

Field mapping is in `docs/findings.md`, sections "Account list" and "Usage history". Rules that the tests do not make obvious:
- `has_smart_meter = not showNonAmiMessage`.
- Strip spaces from `meternumber`.
- `start = end - timedelta(days=numberOfDays)`.
- Sort periods by `end`, ascending.
- An unknown `type` value raises `ParseError`.
- Convert `KeyError`, `TypeError`, and `ValueError` from the payload into `ParseError`. The message names the missing field and no field values.

- [ ] **Step 4: Run the tests and make sure that they pass**

Run: `uv run pytest tests/test_parse.py -v`
Expected: 7 passed.

- [ ] **Step 5: Commit**

```bash
git add src/eversource_api/_parse.py tests/test_parse.py tests/conftest.py
git commit -m "feat: parse account list and usage history"
```

---

### Task 3: Rate arithmetic and bill comparison

**Files:**
- Create: `src/eversource_api/rates.py`
- Test: `tests/test_rates.py`

**Interfaces:**
- Consumes: `DeliverySchedule`, `DeliveryComponent`, `BillingPeriod`, `RateSummary`, `BillComparison`, `ConfigurationError`.
- Produces:

```python
def season_for(day: date) -> Literal["summer", "winter"]
def find_schedule(schedules: Sequence[DeliverySchedule], rate_class: str) -> DeliverySchedule
def delivery_rate(schedule: DeliverySchedule, on: date, area: str | None) -> Decimal
def fixed_monthly(schedule: DeliverySchedule) -> Decimal
def summarize(schedule: DeliverySchedule, *, rate_class: str, supply_rate: Decimal,
              on: date, area: str | None) -> RateSummary
def compare_bill(period: BillingPeriod, summary: RateSummary) -> BillComparison
```

- [ ] **Step 1: Write the failing tests**

Build the schedules in the test file by hand. Do not parse HTML in this task.

```python
# tests/test_rates.py
from datetime import date
from decimal import Decimal as D
import pytest
from eversource_api import rates
from eversource_api.exceptions import ConfigurationError
from eversource_api.models import BillingPeriod, DeliveryComponent as C, DeliverySchedule

GB, CAPE = "Greater Boston, Cambridge and South Shore", "Cape Cod and Martha's Vineyard"
R1 = DeliverySchedule("Residential, Non-Heating", ("R1", "R2"), date(2026, 9, 1), date(2026, 12, 31), (
    C("Customer Charge", D("10.00"), "month", None, None),
    C("Distribution Energy Charge", D("0.09837"), "kWh", None, None),
    C("Transition Energy Charge", D("-0.00077"), "kWh", None, None),
    C("Transmission Charge", D("0.04673"), "kWh", None, None),
    C("Other Charges", D("0.01910"), "kWh", None, None),
    C("Energy Efficiency Charge", D("0.02292"), "kWh", None, GB),
    C("Energy Efficiency Charge", D("0.03738"), "kWh", None, CAPE),
))
HP = DeliverySchedule("Residential Heat Pump Service", ("R1HP", "R2HP"), None, None, (
    C("Customer Charge", D("10.00"), "month", None, None),
    C("Distribution Energy Charge", D("0.09837"), "kWh", "summer", None),
    C("Distribution Energy Charge", D("0.05286"), "kWh", "winter", None),
))
DEC = date(2026, 12, 15)

def test_season_boundaries():
    assert rates.season_for(date(2026, 5, 1)) == "summer"
    assert rates.season_for(date(2026, 10, 31)) == "summer"
    assert rates.season_for(date(2026, 11, 1)) == "winter"
    assert rates.season_for(date(2026, 4, 30)) == "winter"

def test_delivery_rate_selects_area_case_insensitive_substring():
    assert rates.delivery_rate(R1, DEC, "greater boston") == D("0.18635")
    assert rates.delivery_rate(R1, DEC, "Cape Cod") == D("0.20081")

@pytest.mark.parametrize("area", [None, "Nantucket", "c"])
def test_delivery_rate_rejects_missing_unknown_or_ambiguous_area(area):
    with pytest.raises(ConfigurationError):
        rates.delivery_rate(R1, DEC, area)

def test_delivery_rate_selects_season():
    assert rates.delivery_rate(HP, date(2026, 7, 13), None) == D("0.09837")
    assert rates.delivery_rate(HP, DEC, None) == D("0.05286")

def test_fixed_monthly():
    assert rates.fixed_monthly(R1) == D("10.00")

def test_find_schedule_is_case_insensitive_and_lists_known_classes_on_error():
    assert rates.find_schedule([R1, HP], "r1hp") is HP
    with pytest.raises(ConfigurationError, match="R1, R2, R1HP, R2HP"):
        rates.find_schedule([R1, HP], "G1")

def test_summarize_and_compare_bill_reproduce_a_bill():
    summary = rates.summarize(R1, rate_class="R1", supply_rate=D("0.2399000"), on=DEC, area="Greater Boston")
    assert (summary.delivery_rate, summary.total_rate, summary.fixed_monthly) == (D("0.18635"), D("0.42625"), D("10.00"))
    assert (summary.effective_from, summary.effective_to) == (date(2026, 9, 1), date(2026, 12, 31))
    bill = BillingPeriod(date(2026, 11, 15), DEC, 30, D("400.0"), "KWH", D("180.5"), None)
    result = rates.compare_bill(bill, summary)
    assert (result.expected, result.actual, result.difference) == (D("180.50"), D("180.50"), D("0.00"))

def test_compare_bill_difference_is_actual_minus_expected():
    summary = rates.summarize(R1, rate_class="R1", supply_rate=D("0.2399"), on=DEC, area="Greater Boston")
    bill = BillingPeriod(date(2026, 11, 15), DEC, 30, D("400"), "KWH", D("181.60"), None)
    assert rates.compare_bill(bill, summary).difference == D("1.10")
```

- [ ] **Step 2: Run the tests and make sure that they fail**

Run: `uv run pytest tests/test_rates.py -v`
Expected: FAIL with `ImportError: cannot import name 'rates'`.

- [ ] **Step 3: Implement the six functions in `src/eversource_api/rates.py`**

`delivery_rate` sums the `kWh` components that pass both filters:
- Season filter: keep a component with `season is None`, or with `season == season_for(on)`.
- Area filter: keep a component with `area is None`. For components with an area, `area` must match exactly one distinct area value by case-insensitive substring. Zero matches or more than one match raises `ConfigurationError`. The message lists the area values of the schedule. A schedule with no area components ignores `area`.

`compare_bill` computes `expected = usage * total_rate + fixed_monthly`, rounded to cents with `ROUND_HALF_UP`. `actual` is the charge rounded the same way. `difference = actual - expected`.

- [ ] **Step 4: Run the tests and make sure that they pass**

Run: `uv run pytest tests/test_rates.py -v`
Expected: 10 passed.

- [ ] **Step 5: Commit**

```bash
git add src/eversource_api/rates.py tests/test_rates.py
git commit -m "feat: rate arithmetic and bill comparison"
```

---

### Task 4: Delivery rates page parser

**Files:**
- Create: `src/eversource_api/tariff.py`
- Test: `tests/test_tariff.py`

**Interfaces:**
- Consumes: `DeliverySchedule`, `DeliveryComponent`, `ParseError`. The test also uses `rates.delivery_rate` from Task 3.
- Produces:

```python
def parse_delivery_schedules(html: str) -> list[DeliverySchedule]
```

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_tariff.py
from datetime import date
from decimal import Decimal as D
import pytest
from eversource_api import rates
from eversource_api.exceptions import ParseError
from eversource_api.tariff import parse_delivery_schedules

@pytest.fixture
def schedules(load):
    return parse_delivery_schedules(load("delivery_rates_ema.html"))

def test_three_schedules_with_titles_classes_and_dates(schedules):
    assert [s.title for s in schedules] == [
        "Residential, Non-Heating", "Residential Heat Pump Service", "Residential, Heating"]
    assert [s.rate_classes for s in schedules] == [("R1", "R2"), ("R1HP", "R2HP"), ("R3", "R4")]
    assert all((s.effective_from, s.effective_to) == (date(2026, 9, 1), date(2026, 12, 31)) for s in schedules)

def test_r1_components(schedules):
    by_name = {(c.name, c.area): c for c in schedules[0].components}
    assert len(schedules[0].components) == 13
    customer = by_name[("Customer Charge", None)]
    assert (customer.rate, customer.unit) == (D("10.00"), "month")
    assert by_name[("Distribution Energy Charge", None)].rate == D("0.09837")
    assert by_name[("Transition Energy Charge", None)].rate == D("-0.00077")
    assert by_name[("Energy Efficiency Charge", "Greater Boston, Cambridge and South Shore")].rate == D("0.02292")
    assert by_name[("Energy Efficiency Charge", "Cape Cod and Martha's Vineyard")].rate == D("0.03738")
    assert all(c.season is None for c in schedules[0].components)

def test_heat_pump_components_have_seasons(schedules):
    seasonal = {(c.name, c.season): c.rate for c in schedules[1].components if c.season}
    assert seasonal == {
        ("Distribution Energy Charge", "summer"): D("0.09837"),
        ("Distribution Energy Charge", "winter"): D("0.05286"),
        ("Transmission Charge", "summer"): D("0.04673"),
        ("Transmission Charge", "winter"): D("0.01492"),
    }

def test_parsed_rates_give_the_known_sums(schedules):
    dec = date(2026, 12, 15)
    assert rates.delivery_rate(schedules[0], dec, "Greater Boston") == D("0.18635")
    assert rates.delivery_rate(schedules[1], dec, "Greater Boston") == D("0.10807")
    assert rates.fixed_monthly(schedules[2]) == D("10.00")

def test_r3_keeps_seven_decimal_places(schedules):
    transition = next(c for c in schedules[2].components if c.name == "Transition Energy Charge")
    assert transition.rate == D("-0.0004477")

def test_page_without_town_raises_parse_error(load):
    with pytest.raises(ParseError, match="town"):
        parse_delivery_schedules(load("delivery_rates_no_town.html"))

def test_unreadable_rate_cell_raises_parse_error(load):
    broken = load("delivery_rates_ema.html").replace("$0.09837", "see tariff")
    with pytest.raises(ParseError, match="Distribution Energy Charge"):
        parse_delivery_schedules(broken)
```

- [ ] **Step 2: Run the tests and make sure that they fail**

Run: `uv run pytest tests/test_tariff.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'eversource_api.tariff'`.

- [ ] **Step 3: Implement `parse_delivery_schedules` in `src/eversource_api/tariff.py`**

Use `BeautifulSoup(html, "html.parser")`. Parsing rules:
- A rate table is a `table` whose header cells contain the text `Delivery Component`.
- `title` is the text of the nearest `h3` before the table.
- Look at the `p` elements between that `h3` and the table. The one that starts with `Rates:` gives the rate classes. Split on commas. Remove `*`, non-breaking spaces, and other space characters.
- The `p` that matches `effective (\w+ \d{1,2}, \d{4})\s*[-–]\s*(\w+ \d{1,2}, \d{4})` gives the two dates. With no match, both dates are `None`.
- For each body row, read cell text with `get_text(" ")`. Replace non-breaking spaces and collapse space runs.
- The rate cell must match `(-)?\s*\$\s*([0-9.]+)\s*per\s*(month|kWh)`. The optional minus sign makes the rate negative. A cell with no match raises `ParseError` that names the component.
- In the name cell, remove every `*`. A parenthetical that starts with `Summer` sets `season="summer"`. One that starts with `Winter` sets `season="winter"`. Any other parenthetical is the area. Remove a trailing `only` from the area. The name is the text before the parenthetical.
- Zero rate tables raises `ParseError("no delivery rate tables found. Make sure that a town is selected")`.

- [ ] **Step 4: Run the tests and make sure that they pass**

Run: `uv run pytest tests/test_tariff.py -v`
Expected: 7 passed.

- [ ] **Step 5: Commit**

```bash
git add src/eversource_api/tariff.py tests/test_tariff.py
git commit -m "feat: parse the delivery rates page"
```

---

### Task 5: Okta sign-in

**Files:**
- Create: `src/eversource_api/auth.py`
- Test: `tests/test_auth.py`

**Interfaces:**
- Consumes: `AuthenticationError`, `MfaRequiredError`.
- Produces:

```python
DEFAULT_USER_AGENT: str   # a current desktop Chrome string

@dataclass(frozen=True, slots=True)
class OktaConfig:
    host: str = "https://eversource-external.okta.com"
    issuer: str = "https://eversource-external.okta.com/oauth2/ausrjxam6icWYMIj41t7"
    client_id: str = "0oarjx5m8i3r1586a1t7"
    redirect_uri: str = "https://www.eversource.com/security/account/Login"
    scope: str = "openid email profile"

class OktaAuth:
    def __init__(self, session: aiohttp.ClientSession, username: str, password: str, *,
                 config: OktaConfig = OktaConfig(), user_agent: str = DEFAULT_USER_AGENT) -> None
    async def access_token(self) -> str
    def invalidate(self) -> None
```

- [ ] **Step 1: Write the failing tests**

Use `aioresponses`. Shared constants in the test file: `AUTHN = "https://eversource-external.okta.com/api/v1/authn"`, `AUTHORIZE = re.compile(r"https://eversource-external\.okta\.com/oauth2/ausrjxam6icWYMIj41t7/v1/authorize\?.*")`, `TOKEN = ".../oauth2/ausrjxam6icWYMIj41t7/v1/token"`. A helper `mock_success(m, token="tok-1", expires_in=3600)` registers these three replies:
- `POST AUTHN` returns 200 with `{"status": "SUCCESS", "sessionToken": "st-1"}`.
- `GET AUTHORIZE` returns 302 with the header `Location: https://www.eversource.com/security/account/Login?code=code-1&state=<any>`.
- `POST TOKEN` returns 200 with `{"access_token": token, "expires_in": expires_in, "token_type": "Bearer"}`.

Tests and their assertions:

```python
async def test_access_token_runs_the_three_step_flow():
    # assert the returned value is "tok-1"
    # authn request: JSON body == {"username": "user", "password": "pw"}
    # authorize request query: client_id == "0oarjx5m8i3r1586a1t7", response_type == "code",
    #   scope == "openid email profile", sessionToken == "st-1", prompt == "none",
    #   code_challenge_method == "S256", redirect_uri == the configured value,
    #   and allow_redirects is False
    # token request form: grant_type == "authorization_code", code == "code-1",
    #   and base64url(sha256(code_verifier)) without padding == the code_challenge that was sent

async def test_token_is_cached_until_near_expiry():
    # two calls to access_token() cause exactly one POST to AUTHN

async def test_token_with_less_than_60_seconds_left_is_replaced():
    # first flow returns expires_in=30. The second call does the flow again and returns "tok-2"

async def test_invalidate_forces_a_new_sign_in():
    # after invalidate(), the next call does the flow again

async def test_concurrent_calls_share_one_sign_in():
    # asyncio.gather of five access_token() calls causes exactly one POST to AUTHN

async def test_wrong_password_raises_and_does_not_retry():
    # POST AUTHN returns 401 {"errorCode": "E0000004"}
    # pytest.raises(AuthenticationError). Exactly one POST to AUTHN. No GET to AUTHORIZE

@pytest.mark.parametrize("status", ["MFA_REQUIRED", "MFA_ENROLL"])
async def test_second_factor_status_raises_mfa_required(status):
    # POST AUTHN returns 200 {"status": status}. pytest.raises(MfaRequiredError). No GET to AUTHORIZE

@pytest.mark.parametrize("status", ["LOCKED_OUT", "PASSWORD_EXPIRED"])
async def test_other_status_raises_authentication_error_with_the_status(status):
    # pytest.raises(AuthenticationError, match=status)

async def test_authorize_without_code_raises_authentication_error():
    # Location is ".../Login?error=login_required&error_description=x"
    # pytest.raises(AuthenticationError, match="login_required")

async def test_errors_do_not_contain_the_password():
    # for the 401 case, "pw" does not occur in str(error) or repr(error)
```

- [ ] **Step 2: Run the tests and make sure that they fail**

Run: `uv run pytest tests/test_auth.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'eversource_api.auth'`.

- [ ] **Step 3: Implement `OktaConfig` and `OktaAuth` in `src/eversource_api/auth.py`**

The flow is in `docs/findings.md`, section "Token flow". Decisions that the tests do not fix:
- Create `code_verifier` with `secrets.token_urlsafe(48)`. Create `state` and `nonce` with `secrets.token_urlsafe(16)`.
- Guard the flow with one `asyncio.Lock`. Read the cache again after the lock is acquired.
- Store the expiry from `time.monotonic()`.
- Map `aiohttp.ClientError` and `TimeoutError` to `AuthenticationError("sign-in request failed")` with `raise ... from err`.

- [ ] **Step 4: Run the tests and make sure that they pass**

Run: `uv run pytest tests/test_auth.py -v`
Expected: 12 passed.

- [ ] **Step 5: Commit**

```bash
git add src/eversource_api/auth.py tests/test_auth.py
git commit -m "feat: Okta sign-in with token cache"
```

---

### Task 6: Client for accounts and usage

**Files:**
- Create: `src/eversource_api/client.py`
- Modify: `src/eversource_api/__init__.py` (export `EversourceClient`)
- Test: `tests/test_client.py`

**Interfaces:**
- Consumes: `OktaAuth.access_token()`, `OktaAuth.invalidate()`, `DEFAULT_USER_AGENT`, `parse_accounts`, `parse_usage`, `ApiError`.
- Produces:

```python
BASE_URL = "https://www.eversource.com"

class EversourceClient:
    def __init__(self, username: str, password: str, *,
                 session: aiohttp.ClientSession | None = None,
                 user_agent: str = DEFAULT_USER_AGENT) -> None
    async def __aenter__(self) -> "EversourceClient"
    async def __aexit__(self, *exc_info) -> None
    async def close(self) -> None
    async def get_accounts(self) -> list[Account]
    async def get_usage(self, account: Account, *, months: int = 36) -> UsageHistory
```

- [ ] **Step 1: Write the failing tests**

Replace the auth object in tests with a stub that returns `"tok-1"`, then `"tok-2"` after `invalidate()`. Use the fixtures for response bodies.

```python
async def test_get_accounts_sends_token_and_user_agent(load):
    # GET https://www.eversource.com/account/api/account with query
    #   getServiceAccountsAndMeterDetails=true, isActiveOnly=false, isLegacyIncluded=false
    # headers: Authorization == "Bearer tok-1", User-Agent == DEFAULT_USER_AGENT
    # result: two accounts. The second has billing_account == 51000000001

async def test_get_usage_sends_the_documented_parameters(load):
    # for the electric account, GET /billing/api/usage/usage with query
    #   webId=testuser, billingAccount=51000000001, sourceDomain=U4, monthOfData=36,
    #   serviceAccount=5100000011, serviceType=electric, meterNumber=E0000001
    # result.latest.usage == Decimal("400.0")

async def test_get_usage_fetches_accounts_first_when_web_id_is_unknown(load):
    # a new client calls get_usage(account) directly. The account list is requested once

async def test_get_usage_honors_months(load):
    # get_usage(account, months=12) sends monthOfData=12

async def test_401_causes_one_new_sign_in_and_one_retry(load):
    # first reply 401, second reply 200. invalidate() is called once.
    # the second request has Authorization == "Bearer tok-2". The call succeeds

async def test_second_401_raises_api_error(load):
    # two 401 replies. pytest.raises(ApiError) with status == 401. Exactly two requests

async def test_server_error_raises_api_error_without_query_string():
    # reply 500 for the usage URL. error.status == 500, error.path == "/billing/api/usage/usage"
    # "testuser" and "51000000001" do not occur in str(error)

async def test_non_json_body_raises_parse_error():
    # reply 200 with an HTML body. pytest.raises(ParseError)

async def test_close_closes_only_a_session_that_the_client_created():
    # client without a session argument: its session is closed after "async with"
    # client with a given session: that session is still open after "async with"
```

- [ ] **Step 2: Run the tests and make sure that they fail**

Run: `uv run pytest tests/test_client.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'eversource_api.client'`.

- [ ] **Step 3: Implement `EversourceClient` in `src/eversource_api/client.py`**

- A session that the client creates uses `aiohttp.ClientTimeout(total=30)`.
- One private method does every authenticated GET: add the two headers, retry once after a 401, raise `ApiError(status, path)` for any other status that is not 200.
- Cache `web_id` after the first account list request.
- For the optional usage parameters, use the first meter that has a meter number. If no meter has one, use the first meter. Omit a parameter that has an empty value. For `serviceType`, the test value `electric` is `account.service_type.value`.
- Map `aiohttp.ClientError` and `TimeoutError` to `ApiError(0, path)`.

- [ ] **Step 4: Run the tests and make sure that they pass**

Run: `uv run pytest tests/test_client.py -v`
Expected: 9 passed.

- [ ] **Step 5: Commit**

```bash
git add src/eversource_api/client.py src/eversource_api/__init__.py tests/test_client.py
git commit -m "feat: client for accounts and usage history"
```

---

### Task 7: Town search, delivery rates fetch, and rate summary

**Files:**
- Modify: `src/eversource_api/client.py`
- Test: `tests/test_client_rates.py`

**Interfaces:**
- Consumes: `parse_delivery_schedules`, `rates.find_schedule`, `rates.summarize`, `Town`, `ConfigurationError`, `ParseError`, and `get_usage` from Task 6.
- Produces, as methods of `EversourceClient`:

```python
RATES_PATH = "/residential/account-billing/manage-bill/about-your-bill/rates-tariffs/electric-delivery-rates"

async def find_towns(self, text: str) -> list[Town]
async def get_delivery_schedules(self, town_id: str) -> list[DeliverySchedule]
async def get_rate_summary(self, account: Account, *, town_id: str, rate_class: str = "R1",
                           area: str | None = None, on: date | None = None) -> RateSummary
```

- [ ] **Step 1: Write the failing tests**

```python
async def test_find_towns():
    # GET /esapi/search/towns/typeahead/Boston?max=50 with header Content-Type: application/json
    # reply [{"Id": "id-ct", "Title": "Boston, CT"}, {"Id": "id-ma", "Title": "Boston, MA"}]
    # result == [Town("id-ct", "Boston, CT"), Town("id-ma", "Boston, MA")]
    # the request has no Authorization header

async def test_find_towns_encodes_the_text():
    # find_towns("West Tisbury") requests .../typeahead/West%20Tisbury?max=50

async def test_get_delivery_schedules_selects_the_town_then_reads_the_page(load):
    # request order: GET RATES_PATH, GET /esapi/personalization/regions/segmentslotter/by-town/id-ma,
    #   GET RATES_PATH
    # the slotter reply is the JSON value true with Set-Cookie: .PERSONALIZATION=p1
    # the last request sends the cookie .PERSONALIZATION=p1
    # no request has an Authorization header
    # result has three schedules

async def test_slotter_reply_other_than_true_raises_configuration_error():
    # the slotter replies false. pytest.raises(ConfigurationError, match="town")

async def test_page_without_tables_raises_parse_error(load):
    # the last GET returns delivery_rates_no_town.html. pytest.raises(ParseError)

async def test_get_rate_summary_for_the_electric_account(load):
    # summary = await client.get_rate_summary(electric, town_id="id-ma", area="Greater Boston",
    #                                         on=date(2026, 12, 15))
    # (summary.supply_rate, summary.delivery_rate, summary.total_rate, summary.fixed_monthly)
    #   == (Decimal("0.2399000"), Decimal("0.18635"), Decimal("0.4262500"), Decimal("10.00"))
    # summary.rate_class == "R1"

async def test_get_rate_summary_defaults_on_to_today(load):
    # with no "on" argument, the call succeeds and uses date.today()

async def test_get_rate_summary_without_supply_rate_raises_configuration_error(load):
    # for the gas account, pytest.raises(ConfigurationError, match="supply rate")
```

- [ ] **Step 2: Run the tests and make sure that they fail**

Run: `uv run pytest tests/test_client_rates.py -v`
Expected: FAIL with `AttributeError: 'EversourceClient' object has no attribute 'find_towns'`.

- [ ] **Step 3: Implement the three methods in `src/eversource_api/client.py`**

- These requests are public. Send the `User-Agent` header and no token.
- Do not depend on the cookie jar of the session, because a caller can pass a shared session. Collect `response.cookies` from the first page request and from the slotter request. Send them with the `cookies=` argument of the last request.
- Encode the town text with `urllib.parse.quote(text, safe="")`.
- A status that is not 200 raises `ApiError(status, path)`.

- [ ] **Step 4: Run the tests and make sure that they pass**

Run: `uv run pytest -v`
Expected: all tests pass, 57 in total.

- [ ] **Step 5: Commit**

```bash
git add src/eversource_api/client.py tests/test_client_rates.py
git commit -m "feat: town search, delivery schedules, and rate summary"
```

---

### Task 8: Command-line tool, README, and live run

**Files:**
- Create: `src/eversource_api/cli.py`, `README.md`
- Test: `tests/test_cli.py`

**Interfaces:**
- Consumes: every public method of `EversourceClient`, `rates.compare_bill`, `EversourceError`.
- Produces:

```python
def main(argv: Sequence[str] | None = None) -> int
def to_jsonable(value: object) -> object
def load_credentials(secrets_dir: Path | None, env: Mapping[str, str]) -> tuple[str, str]
```

Commands:

| Command | Output |
|---|---|
| `eversource-api towns <text>` | List of `{id, title}` |
| `eversource-api accounts` | List of accounts |
| `eversource-api usage [--account N] [--months M]` | Usage history |
| `eversource-api rates --town-id ID [--account N] [--rate-class R1] [--area TEXT]` | `{summary, last_bill}` where `last_bill` is the bill comparison for the latest period |

Global option: `--secrets-dir DIR`. `--account` is a billing account number. Its default is the first electric account.

- [ ] **Step 1: Write the failing tests**

```python
def test_to_jsonable_converts_models():
    # Decimal("0.42625") -> "0.42625", date(2026, 12, 15) -> "2026-12-15",
    # ServiceType.ELECTRIC -> "electric", a dataclass -> dict with the same field names,
    # a tuple -> list, None -> None. A property such as average_rate is included for BillingPeriod

def test_load_credentials_reads_and_strips_files(tmp_path):
    # files "username" with "user\n" and "password" with "pw\n" -> ("user", "pw")

def test_load_credentials_falls_back_to_environment():
    # load_credentials(None, {"EVERSOURCE_USERNAME": "u", "EVERSOURCE_PASSWORD": "p"}) == ("u", "p")

def test_load_credentials_missing_raises_configuration_error(tmp_path):
    # empty directory and empty environment -> ConfigurationError that names both sources

def test_rates_command_prints_summary_and_last_bill(capsys, monkeypatch, load):
    # replace EversourceClient with a fake that returns the parsed fixtures
    # main(["--secrets-dir", str(d), "rates", "--town-id", "id-ma", "--area", "Greater Boston"]) == 0
    # out = json.loads(capsys.readouterr().out)
    # out["summary"]["total_rate"] == "0.4262500"
    # out["last_bill"]["difference"] == "0.00" and out["last_bill"]["expected"] == "180.50"

def test_unknown_account_number_exits_with_1(capsys, monkeypatch):
    # main([... "usage", "--account", "999"]) == 1. stderr names the known account numbers

def test_eversource_error_exits_with_1_and_prints_one_line(capsys, monkeypatch):
    # the fake client raises MfaRequiredError("second factor required")
    # return value 1. stderr == "error: second factor required\n". stdout is empty
```

- [ ] **Step 2: Run the tests and make sure that they fail**

Run: `uv run pytest tests/test_cli.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'eversource_api.cli'`.

- [ ] **Step 3: Implement `cli.py`**

Use `argparse` and `asyncio.run`. Print with `json.dumps(to_jsonable(result), indent=2)`. The rates command uses the end date of the latest billing period as `on` for the bill comparison, and today's date for the summary.

- [ ] **Step 4: Run the tests and make sure that they pass**

Run: `uv run pytest -v && uv run ruff check .`
Expected: all tests pass, 64 in total. Ruff reports no errors.

- [ ] **Step 5: Write `README.md`**

Sections: what the package does, install, a library example of 15 lines at most, the four commands, configuration of rate class and area, limits. Copy the limits from `docs/findings.md`, section "Limits". Add the two limits from "Design Decisions": no assistance discount, and season by end date. State that the route is unofficial.

- [ ] **Step 6: Run the tool against the real account**

This step uses the network and the real credentials in `.secrets/`. Do it one time. Do not repeat it in a loop.

Run: `uv run eversource-api --secrets-dir .secrets towns Boston`
Expected: a list that contains a town with the title `Boston, MA`. Use its `id` in the next command.

Run: `uv run eversource-api --secrets-dir .secrets rates --town-id <id> --area "Greater Boston"`
Expected: exit code 0. `summary.supply_rate` is `"0.2399000"`. `last_bill.actual` is `"180.50"`.
Until December 31, 2026, `summary.delivery_rate` is `"0.18635"` and `last_bill.difference` is `"0.00"`.
After that date the delivery rate is different. A `last_bill.difference` of a few dollars is then the correct result, because the December bill used the old rates.

If the command fails, stop and report the error text. Do not change the fixtures to match a live response without a review.

- [ ] **Step 7: Commit**

```bash
git add src/eversource_api/cli.py tests/test_cli.py README.md
git commit -m "feat: command-line tool and README"
```
