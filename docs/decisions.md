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

## Known open problems

- A rates page with broken text encoding, or a deleted cookie, can cause an unclear failure.
- One empty field in one billing period fails the whole history.
- All causes of a missing rates table give the same message.
- A client that is used again after `close()` leaks connections.
- Error tracebacks can contain the account number.
- No test covers a period with zero usage in the bill comparison.
- Connecticut and New Hampshire rates pages do not parse.
