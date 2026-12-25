"""Command-line tool that prints JSON."""

import argparse
import asyncio
import json
import logging
import os
import sys
from collections.abc import Mapping, Sequence
from dataclasses import fields, is_dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path

from . import rates
from .client import EversourceClient
from .exceptions import ConfigurationError, EversourceError
from .models import Account, ServiceType


def to_jsonable(value: object) -> object:
    """Convert models to plain JSON types. Decimals become strings."""
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, date):
        return value.isoformat()
    if is_dataclass(value):
        names = [f.name for f in fields(value)]
        names += [n for n, v in vars(type(value)).items() if isinstance(v, property)]
        return {name: to_jsonable(getattr(value, name)) for name in names}
    if isinstance(value, dict):
        return {key: to_jsonable(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [to_jsonable(item) for item in value]
    return value


def load_credentials(secrets_dir: Path | None, env: Mapping[str, str]) -> tuple[str, str]:
    """Read the files "username" and "password", else the environment."""
    if secrets_dir is not None:
        try:
            username, password = (
                (secrets_dir / name).read_text(encoding="utf-8").strip()
                for name in ("username", "password")
            )
        except FileNotFoundError:
            pass
        except (OSError, UnicodeError):
            raise ConfigurationError(f"cannot read the files in {secrets_dir}") from None
        else:
            if username and password:
                return username, password
    username = env.get("EVERSOURCE_USERNAME", "")
    password = env.get("EVERSOURCE_PASSWORD", "")
    if username and password:
        return username, password
    raise ConfigurationError(
        "no credentials. Use --secrets-dir with the files username and password, "
        "or set EVERSOURCE_USERNAME and EVERSOURCE_PASSWORD"
    )


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="eversource-api", description=__doc__)
    parser.add_argument("--secrets-dir", type=Path, metavar="DIR")
    parser.add_argument("--cache-dir", type=Path, metavar="DIR")
    parser.add_argument("--no-cache", action="store_true", help="always read the site")
    commands = parser.add_subparsers(dest="command", required=True)
    towns = commands.add_parser("towns", help="find a town ID")
    towns.add_argument("text")
    commands.add_parser("accounts", help="list the accounts")
    usage = commands.add_parser("usage", help="show the usage history")
    usage.add_argument("--account", type=int, metavar="N")
    usage.add_argument("--months", type=int, default=36, metavar="M")
    rate = commands.add_parser("rates", help="show the total rate and check the last bill")
    rate.add_argument("--town-id", required=True, metavar="ID")
    rate.add_argument("--account", type=int, metavar="N")
    rate.add_argument("--rate-class", default="R1")
    rate.add_argument("--area", metavar="TEXT")
    return parser


def _select_account(accounts: Sequence[Account], number: int | None) -> Account:
    # A closed account can come first in the list, for example after a move.
    for account in sorted(accounts, key=lambda a: a.is_closed):
        if number is None and account.service_type is ServiceType.ELECTRIC:
            return account
        if account.billing_account == number:
            return account
    known = ", ".join(str(a.billing_account) for a in accounts) or "none"
    wanted = "electric account" if number is None else f"account {number}"
    raise ConfigurationError(f"no {wanted}. Known account numbers: {known}")


async def _rates(client: EversourceClient, args: argparse.Namespace) -> dict:
    account = _select_account(await client.get_accounts(), args.account)
    history = await client.get_usage(account)
    if history.supply_rate is None:
        raise ConfigurationError(f"the {account.service_type} account has no supply rate")
    schedules = await client.get_delivery_schedules(args.town_id)
    schedule = rates.find_schedule(schedules, args.rate_class)

    def summary(on: date):
        return rates.summarize(
            schedule,
            rate_class=args.rate_class.upper(),
            supply_rate=history.supply_rate,
            on=on,
            area=args.area,
            usage_stale_since=history.stale_since,
        )

    period = history.latest
    return {
        "summary": summary(date.today()),
        # The season of the bill is the season of its end date.
        "last_bill": rates.compare_bill(period, summary(period.end)) if period else None,
    }


def _cache_dir(args: argparse.Namespace) -> Path | None:
    if args.no_cache:
        return None
    if args.cache_dir:
        return args.cache_dir
    base = os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache"
    return Path(base) / "eversource-api"


async def _run(args: argparse.Namespace) -> object:
    # The town search is public, so it needs no credentials.
    if args.command == "towns":
        credentials = ("", "")
    else:
        credentials = load_credentials(args.secrets_dir, os.environ)
    async with EversourceClient(*credentials, cache_dir=_cache_dir(args)) as client:
        if args.command == "towns":
            return await client.find_towns(args.text)
        if args.command == "accounts":
            return await client.get_accounts()
        if args.command == "usage":
            account = _select_account(await client.get_accounts(), args.account)
            return await client.get_usage(account, months=args.months)
        return await _rates(client, args)


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    logging.basicConfig(format="warning: %(message)s", level=logging.WARNING)
    try:
        result = asyncio.run(_run(args))
    except EversourceError as err:
        print(f"error: {err}", file=sys.stderr)
        return 1
    print(json.dumps(to_jsonable(result), indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
