# Eversource integration for Home Assistant: design

## Intent

The owner wants an accurate electricity rate in Home Assistant, a sensor that follows each rate change, and billed usage in the Energy dashboard.
The owner uses a supply rate change as the signal to look for a new electricity supplier.

## Goals

- Sensors for the supply rate, the delivery rate, the total rate, and the end date of the delivery rates.
- Billed usage and billed cost as external statistics (history records with past timestamps).
- Setup, new sign-in, and later changes in the Home Assistant interface.

## Non-goals

- Alerts, events, or notifications. The owner writes an automation on a sensor.
- A comparison with the Basic Service rate.
- Gas accounts.
- Estimates for the current billing cycle.
- Second-factor sign-in. The component stores the TOTP secret, but the library does not use it yet.
- Changes to the Energy dashboard of the owner.

## Anti-goals

- A wrong number that looks correct.
- A sensor change that is not a real rate change.
- Repeated sign-in attempts with a rejected password, because they can lock the account.

## Approaches

1. One update that reads usage and delivery rates together, and uses the file cache of the library. The owner picked this. It has the least code. The delivery rate alone does not help the owner.
2. Two independent updates, each with its own stored values. More code. The delivery rate continues to update without sign-in, which does not help the owner.
3. The second approach, with the cache removed from the library. This changes a command-line tool that works.

The component makes the web requests in the Home Assistant process. There is no add-on.

## Library changes (`eversource-api` 0.2.0)

- `CredentialsRejectedError`, a subclass of `AuthenticationError`, for a rejected username or password and for a bad account status. Network failures stay `AuthenticationError`.
- `EversourceClient.sign_in_rejection` returns the stored rejection or `None`. If old data exists, the cache hides the exception, so the component needs another way to see it.
- Cache files are read and written in a thread, because file access blocks the Home Assistant event loop.
- The behavior of the command-line tool does not change.

## Updates

- The coordinator updates every 6 hours. The library cache lasts 24 hours, so most updates make no request. An interval of 24 hours can skip a day.
- The cache directory is `.storage/eversource/<entry_id>` in the configuration directory. If the user removes the entry, the component deletes the directory. Statistics stay.
- If a refresh fails, the sensors keep the last good value. The cache also provides it after a restart.
- The binary sensor `stale` is on if the values are old. All other sensors have the same value as the attribute `stale`.

| Condition | Result |
|---|---|
| Rejected credentials | Home Assistant asks for the password. Old values stay. No new attempt with the old password. |
| Second factor required | Repair issue `mfa_required`. Old values stay. No password request. |
| Delivery rates past their end date | Repair issue `delivery_rates_ended`. New rates remove it. |
| Other failure | Old values stay. Without old values, setup is tried again later. |

## Sensors

| Key | Unit |
|---|---|
| `supply_rate` | USD/kWh |
| `delivery_rate` | USD/kWh |
| `total_rate` | USD/kWh |
| `delivery_rates_end` | date |
| `last_bill_amount` | USD |
| `last_bill_date` | date, the end of the last billing period |

Rates are reported as floats, so that `0.2399000` and `0.2399` are the same state.

## Statistics

- IDs: `eversource:<account>_energy` in kWh and `eversource:<account>_cost` in USD.
- The cost is the amount on the bill, which includes the fixed charge. It is not usage multiplied by the rate.
- Each period covers local midnight on `start` up to local midnight on `end`, in the `America/New_York` time zone. Usage and cost are spread evenly over the hours, and the total stays exact.
- All periods that Eversource returns are imported, up to 36.
- The oldest period disappears each month. The running sum must continue from the last stored sum before the first period, so that no month shows a drop.
- The component compares the result with the stored rows and writes only from the first difference.
- A corrected bill replaces the old values.

## Setup

1. Username and password.
2. The account. With only one open electric account, setup skips this step.
3. The town: a search text, then a choice.
4. The rate class, then the area. Without areas in the schedule, setup skips the area.
5. A result page with the last bill, the calculated amount, and the difference. The user can finish or go back to the rate class. A difference does not block setup.

The unique ID is the billing account number.
A new sign-in asks for the password.
Reconfiguration offers the password, the authenticator secret, or the town and rate class.
A stored password or secret is never shown in a form. The authenticator secret has its own page under reconfiguration, so that a browser cannot fill the saved password into it.

## Constraints

- Code in `custom_components/eversource/`, because HACS requires it. The uv project and tests in `packages/ha-eversource/`.
- The library is not on PyPI. The owner publishes it. Nothing is pushed or published as part of this work.
- Home Assistant pins its own aiohttp version, and the library is not tested with aiohttp 3.14. One integration test runs the real library against a local server with the aiohttp version of Home Assistant.

## Left to the builder

Internal file layout beyond the plan, helper names, and the exact wording of forms.
