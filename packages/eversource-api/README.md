# eversource-api

An async Python package for Eversource residential accounts.
It signs in, reads usage for each billing period, and reports the total electricity rate.
The total rate is the supply rate plus the delivery rate, in dollars for each kWh.

This route is unofficial.
Eversource does not support it and can change it without notice.

## Install

The package needs Python 3.12 or later.
From the repository root, run:

```bash
uv sync --project packages/eversource-api    # for development
pip install ./packages/eversource-api        # to install into another environment
```

## Library use

```python
import asyncio
from eversource_api import EversourceClient, ServiceType

async def main():
    async with EversourceClient("username", "password") as client:
        accounts = await client.get_accounts()
        electric = next(a for a in accounts if a.service_type is ServiceType.ELECTRIC)
        town = next(t for t in await client.find_towns("Boston") if t.title == "Boston, MA")
        rate = await client.get_rate_summary(electric, town_id=town.id, area="Greater Boston")
        print(rate.total_rate, rate.fixed_monthly)

asyncio.run(main())
```

Every error that the package raises on purpose is a subclass of `EversourceError`.

`CredentialsRejectedError` is a subclass of `AuthenticationError`.
The client raises it after Okta rejects the username, the password, or the account status.
A network failure raises `AuthenticationError` and not the subclass.
`MfaRequiredError` is not a `CredentialsRejectedError`.
After a rejection, the client does not try the same credentials again.

If a cache directory is set and old data exists, a failed sign-in does not raise.
The client returns the old data instead.
In that case `client.sign_in_rejection` holds the rejection, or `None` if there is none.
Cache files are read and written in a worker thread, so they do not block the event loop.

## Command-line use

```bash
eversource-api towns Boston
eversource-api accounts
eversource-api usage [--account N] [--months M]
eversource-api rates --town-id ID [--account N] [--rate-class R1] [--area TEXT]
```

In a copy of this repository, put `uv run --project packages/eversource-api` before each command.
The default account is the first open electric account in the list.
After Okta rejects a username or password, a client does not try them again. Create a new client after you correct them.

The `accounts`, `usage`, and `rates` commands need your credentials.
Set `EVERSOURCE_USERNAME` and `EVERSOURCE_PASSWORD`, or give the option `--secrets-dir DIR` before the command.
The directory holds two files with the names `username` and `password`.
Do not commit that directory.

## Output

`eversource-api rates` prints JSON like this. The values are examples.

```json
{
  "summary": {
    "rate_class": "R1",
    "supply_rate": "0.1500000",
    "delivery_rate": "0.18635",
    "total_rate": "0.3363500",
    "fixed_monthly": "10.00",
    "effective_from": "2026-09-01",
    "effective_to": "2026-12-31",
    "stale": false,
    "warnings": []
  },
  "last_bill": { "expected": "178.18", "actual": "178.18", "difference": "0.00", "period": {} }
}
```

Rates are in dollars for each kWh. `fixed_monthly` is in dollars for each month.
The command exits with status 1 and prints one `error:` line if it fails.

## Cache

The command-line tool saves the account list, the bill history, and the delivery rates in `~/.cache/eversource-api/`, and reads the site again after 24 hours.
A new bill therefore shows up within a day.
Use `--cache-dir DIR` for another directory, or `--no-cache` to always read the site.
In the library, the cache is off unless you give `cache_dir=Path(...)` to `EversourceClient`.

The files hold account data, such as your address and usage, and only your user can read them.
They do not hold your password or a token.

If a refresh fails, the package logs a warning and returns the old data.
The `rates` summary then has `stale: true` and a list of `warnings`.
Accounts, usage histories, and delivery schedules have a `stale_since` time.
Saved delivery rates are returned also after their end date, with a warning that names that date.

## Rate class and area

Eversource does not report your rate class or your energy efficiency area, so you supply them.

| Rate class | Service |
|---|---|
| `R1`, `R2` | Residential, no electric heat |
| `R1HP`, `R2HP` | Residential with a heat pump |
| `R3`, `R4` | Residential with electric heat |

Give an area only if your rates page lists areas, as the Eastern Massachusetts page does.
The area is a part of one of these names, for example `Greater Boston` or `Cape Cod`:

- Greater Boston, Cambridge and South Shore
- Cape Cod and Martha's Vineyard

The `last_bill` result of the `rates` command compares your last bill with the calculated amount.
A difference of `0.00` shows that the rate class and the area are correct.

## Limits

- Granularity: one record for each billing cycle. Hourly and daily data do not exist for a meter that is not a smart meter.
- Register readings: the package returns consumption for each period. It does not return the reading on the meter dial.
- Rate class: Eversource does not return the rate class or the energy efficiency area. You must supply them.
- Supply rate lag: the supply rate is the rate of the last bill.
- Bills that span a rate change: for a period that has two delivery rates, the bill comparison shows a small difference.
- Old bills: the comparison uses the delivery rates that are on the page today. After a rate change, a difference of a few dollars is correct.
- Gas: the gas account returns usage in therms and charges, but no supply rate. The package has no gas delivery rates.
- Regions: only Massachusetts was tested. Connecticut and New Hampshire pages do not parse.
- Saved bill data has no age limit. If a refresh fails, you get the old data with a warning.
- Bot filter: the site let scripted requests through in the tests. Frequent polling can change that. Run the tool only as often as you need.
- Second factor: sign-in does not work for an account with a second factor.
- Assistance rates: the 42% discount for `R2`, `R2HP`, and `R4` is not applied.
- Season: the season of a billing period is the season of its end date. Summer is May through October.

## License

MIT. See [LICENSE](LICENSE).
