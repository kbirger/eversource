# Implementation decisions

These are the decisions made while the library was built (December 2026).
[findings.md](findings.md) records how the Eversource site behaves.
The plan in `superpowers/plans/` shows the first design. Where the two differ, this file is correct.

## Repository

- Each component is a separate uv project with its own lock file. There is no uv workspace, because Home Assistant pins its own versions of Python and aiohttp.
- `ruff.toml` at the root applies to all components. The lint rules are E4, E7, E9, F, I, UP, and B (without B008).
- The library uses Python 3.12 for development.
- The library tests pin `aiohttp<3.14`, because aioresponses 0.7.9 fails with 3.14. Users can install any version from 3.9. Versions 3.14 and later are not tested.

## Sign-in

- After Okta rejects a username, a password, or the account status, the client does not send them again. Repeated attempts can lock the account. Network errors, 429, and 5xx can be tried again.
- Request errors are not chained to sign-in errors, because a request URL can hold the session token.

## Rates page

- The last page request has no `.SEGMENT` cookie. With it, the site serves a stored copy that can be empty. See findings.md.
- The town lookup uses a separate session without a cookie jar, so that only the chosen cookies are sent.

## Errors instead of wrong numbers

- A schedule with no per-kWh charge is an error, not a rate of zero.
- Two rows with the same charge name for one date and area are an error.
- A note in brackets that is not a season or an "... only" area is an error.
- An area for a schedule that lists no areas is an error.
- A supply rate of zero or less counts as missing.

## Accounts

- The default account is the first open electric account. A closed account can come first in the list.
- The `serviceType` parameter comes from the account type. The meter field `serviceaccounttype` was empty in all tests.
- The `towns` command needs no credentials.

## Cache

- Accounts, usage history, and rates pages are saved for 24 hours. A new bill shows up within a day.
- Only replies that parse are saved. The files have mode 0600 and hold no password or token.
- If a refresh fails, the old data is returned, logged, and marked as stale.
- Saved delivery rates are used also after their end date, with a warning. Saved bill data has no age limit.
- The cache is on in the command-line tool and off in the library.
- The package reads no bill PDF. The supply rate and bill history come from a JSON endpoint.

## Home Assistant integration

The design is in `superpowers/specs/2026-12-25-ha-integration-design.md`.

- One update reads the accounts, the usage, and the delivery rates. It uses the file cache of the library. The update runs every 6 hours, and the cache lasts 24 hours.
- The integration makes the requests inside Home Assistant. There is no add-on. Each client has its own session, because the cookies of the site must not mix with other integrations.
- Library 0.2.0 adds `CredentialsRejectedError` and `EversourceClient.sign_in_rejection`. Old cached data hides a rejected password, so the integration asks the client after each good update. Cache files are read and written in a thread.
- After a rejected password, Home Assistant starts a new sign-in flow and keeps the old values. The old password is never sent again.
- A second factor creates a repair issue and does not ask for a password. The integration stores the TOTP secret, but nothing reads it.
- The secret has its own page under Reconfigure. In a sign-in form, a browser can fill the saved password into the secret field, and that blocks the sign-in.
- If a refresh fails, the sensors keep the last good value. The attribute `stale` is true after a failed update. An old copy from the library also makes it true. The binary sensor `stale` shows the same value.
- The rate sensors report floats, so that `0.2399000` and `0.2399` are the same state and cause no state change.
- The delivery rates ended: a repair issue shows until new rates appear. The sensors keep the old rates. The library also marks them as stale.
- The config flow stores the full area name, for example `Greater Boston, Cambridge and South Shore`. The library matches on part of the name, and the full name always selects one area.
- Home Assistant 2026.10 builds form schemas with `probatio`, not `voluptuous`. The flow uses `probatio`.
- The flow does not close the sessions that it opens for the sign-in checks. When Home Assistant stops, it closes them.
- Statistics use the IDs `eversource:<account>_energy` and `eversource:<account>_cost`. The cost is the bill amount, which includes the fixed charge.
- Each billing period covers local midnight on its start date up to local midnight on its end date in `America/New_York`. The amounts are split evenly over the UTC hours, and the last hour takes the rounding rest. A period across a daylight saving change has one hour more or one hour less, and its total stays exact.
- The row `state` is the amount of that hour. The row `sum` is the running total.
- The import reads the stored rows from 62 days before the first hour. The base of the running total is the last stored sum before the first hour. When the oldest period leaves the 36-period window, the total keeps going.
- The import writes rows only from the first hour that differs from the stored rows by more than 1e-6. If nothing differs, it writes nothing, because the recorder writes rows one at a time.
- An hour that is stored but no longer in the history is written with `state` 0 and the unchanged running sum.
- If the periods equal the periods of the last import in the same run, the coordinator skips the import. A failed import is logged and tried again at the next update. It does not fail the sensors.
- Periods with a unit other than kWh are skipped with a warning.
- The tests of the integration use Python 3.14 and the Home Assistant test plugin. The test project pins `habluetooth==7.1.2` as Home Assistant does, because a newer version breaks the plugin.
- The statistics tests write about 50000 rows for each full import, which takes about 20 seconds. All other tests replace the import with a mock.
- One end-to-end test runs the real library against a local server. It uses the aiohttp version of Home Assistant (3.14), which the library tests do not use.

## Known open problems

- A rates page with broken text encoding, or a deleted cookie, can cause an unclear failure.
- One empty field in one billing period fails the whole history.
- All causes of a missing rates table give the same message.
- A client that is used again after `close()` leaks connections.
- Error tracebacks can contain the account number.
- No test covers a period with zero usage in the bill comparison.
- Connecticut and New Hampshire rates pages do not parse.
