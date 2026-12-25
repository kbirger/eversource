"""Replace the usage data in the test fixtures with invented values.

Every read date, usage, charge, and temperature comes from a fixed random seed.
Nothing is derived from the old values, so they cannot be worked out again.
Account numbers in the fixtures are already fake.

Run this after you copy a live reply into the fixtures, before you commit:

    python scripts/fuzz_fixtures.py [directory]
"""

import json
import math
import random
import sys
from datetime import date, timedelta
from pathlib import Path

FIXTURES = Path(__file__).resolve().parents[1] / "tests" / "fixtures"
LAST_READ = date(2026, 12, 15)
# The newest period has round numbers, because the tests assert them.
# 400 kWh * (0.2399 + 0.18635) + 10.00 = 180.50
LATEST = {
    "usage_electric.json": (400.0, 180.5),
    "usage_gas.json": (50.0, 95.0),
}


def _read_dates(count: int) -> list[date]:
    """The 15th of each month, oldest first, one more than the periods."""
    newest = LAST_READ.year * 12 + LAST_READ.month - 1
    return [
        date((newest - back) // 12, (newest - back) % 12 + 1, LAST_READ.day)
        for back in range(count, -1, -1)
    ]


def _values(rng: random.Random, name: str, month: int) -> tuple[float, float, float]:
    """Invented usage, charge, and temperature with a yearly pattern."""
    cold = math.cos((month - 1) / 12 * 2 * math.pi)  # 1 in January, -1 in July
    temperature = float(round(52 - 22 * cold + rng.uniform(-4, 4)))
    if name == "usage_gas.json":
        usage = float(round(max(5, 60 + 55 * cold + rng.uniform(-10, 10))))
        charge = round(usage * 1.7 + 10, 2)
    else:
        usage = float(round(450 + 80 * abs(cold) + rng.uniform(-90, 90)))
        charge = round(usage * 0.41 + 10, 2)
    return usage, charge, temperature


def fuzz(directory: Path = FIXTURES) -> None:
    for name, (latest_usage, latest_charge) in LATEST.items():
        path = Path(directory) / name
        payload = json.loads(path.read_text(encoding="utf-8"))
        periods = payload["usageDetails"]
        rng = random.Random(name)
        dates = _read_dates(len(periods))
        for index, period in enumerate(periods):
            start, end = dates[index], dates[index + 1]
            days = (end - start) // timedelta(days=1)
            usage, charge, temperature = _values(rng, name, end.month)
            if index == len(periods) - 1:
                usage, charge, temperature = latest_usage, latest_charge, 40.0
            period.update(
                usageEndDate=f"{end}T00:00:00",
                graphMonth=f"{end}T00:00:00",
                # The site puts the time of the request here, not the start.
                usageStartDate="2026-12-20T12:00:00",
                month=end.month,
                year=end.year,
                numberOfDays=days,
                usageConsumption=usage,
                usageCharge=charge,
                usagePerDay=round(usage / days, 2),
                chargePerDay=round(charge / days, 2),
                averageDailyTemperature=temperature,
            )
        path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    fuzz(Path(sys.argv[1]) if len(sys.argv) > 1 else FIXTURES)
