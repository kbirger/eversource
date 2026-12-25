# Eversource for Home Assistant

This custom integration shows your Eversource electricity rates in Home Assistant.
It also imports your billed usage and cost into the Energy dashboard.
The route is unofficial. Eversource does not support it and can change it without notice.

The integration reads the data with the [eversource-api](../eversource-api/README.md) library.
It works for residential electric accounts in Massachusetts.
Gas accounts are not supported.

## Install

The integration needs Home Assistant 2026.10.4 or later.
The library `eversource-api` 0.2.0 must be on PyPI first. See the release order in the root README.

If you use [HACS](https://hacs.xyz/), follow these steps:

1. Open HACS and add `https://github.com/kbirger/eversource` as a custom repository of type Integration.
2. Install Eversource and restart Home Assistant.

If you do not use HACS, copy the folder `custom_components/eversource` into the `custom_components` folder of your Home Assistant configuration. Then restart Home Assistant.

## Set up

1. Open Devices and services in Home Assistant, and add the integration Eversource.
2. Enter your Eversource user name and password.
3. If you have more than one electric account, choose one.
4. Search for your town and choose it.
5. Choose the rate class. It is on your bill. Most homes use R1.
6. If the delivery rates differ by area, choose your area.
7. Read the result page. It compares the calculated amount with your last bill. A small difference is normal. A large difference means that the rate class or the area is probably wrong. In that case, go back and change them.

To store an authenticator secret for later use, open the integration, choose Reconfigure, and choose Store an authenticator secret. The integration does not use the secret yet.

To change the town, the rate class, or the password later, open the integration and choose Reconfigure.
If Eversource rejects the password, Home Assistant asks for a new one. It does not try the old password again, because repeated attempts can lock your account.

## Sensors

Each account has one device with seven sensors.

| Sensor | Unit | Meaning |
|---|---|---|
| Supply rate | USD/kWh | The supply rate from your bill |
| Delivery rate | USD/kWh | The delivery rate for your rate class, area, and season |
| Total rate | USD/kWh | The supply rate plus the delivery rate |
| Delivery rates end | date | The last day of the published delivery rates |
| Last bill amount | USD | The charge for the last billing period, including the fixed charge |
| Last bill date | date | The meter read date that ends the last billing period |
| Stale data | on or off | On if the other sensors show old data |

If the last update failed, if the data comes from an old copy, or if the delivery rates ended, Stale data is on.
The other six sensors have the same value in the attribute `stale`, as true or false.
Stale data is a diagnostic sensor, so Home Assistant shows it in the Diagnostic section of the device.
If an update fails, the sensors keep the last good value.

The total rate does not include the fixed monthly charge or the assistance discount.

The last bill amount does not include a balance from earlier bills.
The usage data does not include the date that Eversource sent the bill, so the last bill date can be a few days earlier than the date on the bill.

Home Assistant reads the site every 6 hours.
The library keeps a copy for 24 hours, so most updates make no request.

## Repair issues

| Issue | Meaning | What to do |
|---|---|---|
| The delivery rates ended | The end date is in the past and Eversource published no new rates | Wait. When new rates appear, the issue goes away. |
| A second factor is needed | Eversource asks for a code at sign-in | Turn off the second factor and reload the integration. The issue stays until a reload. |

## Statistics and the Energy dashboard

After each update, the integration imports your billing periods as statistics.
Each period runs from midnight on its start date up to midnight on its end date, in the time zone America/New_York.
Home Assistant spreads the usage and the cost evenly over the hours of the period.
The total of each period stays exact, also across a daylight saving change.

| Statistic ID | Unit | Meaning |
|---|---|---|
| `eversource:<account>_energy` | kWh | Billed usage |
| `eversource:<account>_cost` | USD | The amount on the bill, including the fixed charge |

The cost is the amount that you paid. It is not the usage multiplied by a rate.

To add the usage to the Energy dashboard, follow these steps:

1. Open the Energy dashboard configuration in Home Assistant.
2. In the section Electricity grid, choose Add consumption.
3. Choose the statistic `Eversource <account> energy`.
4. Choose Use an entity tracking the total costs, and select `Eversource <account> cost`.
5. If the dashboard lists other grid sources, such as a meter sensor, remove them. The bill already includes the same energy, so two sources count it twice.

The history has up to 36 billing periods.
Each month the oldest period leaves the window.
The integration continues the running total, so no month shows a drop.
If Eversource corrects an old bill, the integration replaces the old values.
If you remove the integration, the statistics stay.

## Example automation

A change of the supply rate can be the signal to look for a new electricity supplier.
If the supply rate changes, this automation sends a message.

```yaml
automation:
  - alias: Eversource supply rate changed
    triggers:
      - trigger: state
        entity_id: sensor.eversource_51000000001_supply_rate
        not_from:
          - unknown
          - unavailable
        not_to:
          - unknown
          - unavailable
    actions:
      - action: notify.notify
        data:
          title: Eversource supply rate changed
          message: >-
            The supply rate changed from {{ trigger.from_state.state }}
            to {{ trigger.to_state.state }} USD/kWh.
```

Replace the account number in the entity ID with yours.
The automation does not fire for a change that Home Assistant finds during a restart.
After a restart, the sensor starts as unavailable, and the trigger ignores that state.
If the supply rate changed while Home Assistant was off, you see the new value but get no message.

## Limits

- Eversource can change its site at any time. Then the sensors keep their last value until a new version of the library works.
- Only Massachusetts rate pages are supported. The pages for Connecticut and New Hampshire do not parse.
- The statistics change once for each bill, not each day.
- Text, email, and phone codes cannot work. Support for an authenticator app is possible later.

## Second factor status

Eversource can ask for a second factor at sign-in.
The library does not support that yet.
If it happens, Home Assistant shows a repair issue, keeps the last values, and does not send the password again.
The authenticator secret that you can enter under Reconfigure is only stored. Nothing reads it.

## Development

Run these commands from the repository root:

```bash
uv run --directory packages/ha-eversource pytest
uv run --project packages/eversource-api ruff check .
```

The tests need Python 3.14. The command `uv sync` downloads it.
The statistics tests write real rows to the recorder, so the full run takes about 5 minutes.
Run `pytest --deselect tests/test_statistics.py` for a quick check.
The tests use the fixtures of the library.
