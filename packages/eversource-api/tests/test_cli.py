import json
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from eversource_api import cli
from eversource_api._parse import parse_accounts, parse_usage
from eversource_api.exceptions import ConfigurationError, MfaRequiredError
from eversource_api.models import BillingPeriod, ServiceType, Town
from eversource_api.tariff import parse_delivery_schedules


@pytest.fixture
def secrets_dir(tmp_path):
    (tmp_path / "username").write_text("user\n")
    (tmp_path / "password").write_text("pw\n")
    return tmp_path


@pytest.fixture
def fake_client(monkeypatch, load):
    class Fake:
        error = None

        def __init__(self, username, password, *, cache_dir=None):
            Fake.cache_dir = cache_dir

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc_info):
            pass

        async def find_towns(self, text):
            return [Town("id-ma", "Boston, MA")]

        async def get_accounts(self):
            if Fake.error:
                raise Fake.error
            return parse_accounts(json.loads(load("accounts.json")))[1]

        async def get_usage(self, account, *, months=36):
            return parse_usage(json.loads(load("usage_electric.json")))

        async def get_delivery_schedules(self, town_id):
            return parse_delivery_schedules(load("delivery_rates_ema.html"))

    monkeypatch.setattr(cli, "EversourceClient", Fake)
    return Fake


def test_to_jsonable_converts_models():
    assert cli.to_jsonable(Decimal("0.42625")) == "0.42625"
    assert cli.to_jsonable(date(2026, 12, 15)) == "2026-12-15"
    assert cli.to_jsonable(ServiceType.ELECTRIC) == "electric"
    assert cli.to_jsonable((Town("a", "b"), None)) == [{"id": "a", "title": "b"}, None]
    period = BillingPeriod(date(2026, 11, 15), date(2026, 12, 15), 30, Decimal(500), "KWH",
                           Decimal(200), None)
    assert cli.to_jsonable(period)["average_rate"] == "0.4"


def test_load_credentials_reads_and_strips_files(secrets_dir):
    assert cli.load_credentials(secrets_dir, {}) == ("user", "pw")


def test_load_credentials_falls_back_to_environment():
    env = {"EVERSOURCE_USERNAME": "u", "EVERSOURCE_PASSWORD": "p"}
    assert cli.load_credentials(None, env) == ("u", "p")


def test_load_credentials_missing_raises_configuration_error(tmp_path):
    with pytest.raises(ConfigurationError) as caught:
        cli.load_credentials(tmp_path, {})
    assert "--secrets-dir" in str(caught.value)
    assert "EVERSOURCE_USERNAME" in str(caught.value)


def test_rates_command_prints_summary_and_last_bill(capsys, fake_client, secrets_dir):
    argv = ["--secrets-dir", str(secrets_dir), "rates", "--town-id", "id-ma",
            "--area", "Greater Boston"]
    assert cli.main(argv) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["summary"]["total_rate"] == "0.4262500"
    assert out["last_bill"]["difference"] == "0.00"
    assert out["last_bill"]["expected"] == "180.50"


def test_unknown_account_number_exits_with_1(capsys, fake_client, secrets_dir):
    assert cli.main(["--secrets-dir", str(secrets_dir), "usage", "--account", "999"]) == 1
    err = capsys.readouterr().err
    assert "51000000001" in err and "52000000002" in err


def test_eversource_error_exits_with_1_and_prints_one_line(capsys, fake_client, secrets_dir):
    fake_client.error = MfaRequiredError("second factor required")
    assert cli.main(["--secrets-dir", str(secrets_dir), "accounts"]) == 1
    captured = capsys.readouterr()
    assert captured.err == "error: second factor required\n"
    assert captured.out == ""


def test_default_account_is_the_first_open_electric_account(load):
    gas, electric = parse_accounts(json.loads(load("accounts.json")))[1]
    closed = replace(electric, billing_account=1, is_closed=True)
    assert cli._select_account([gas, closed, electric], None) is electric
    assert cli._select_account([gas, closed], None) is closed
    assert cli._select_account([closed, electric], 1) is closed


@pytest.mark.parametrize(("options", "expected"), [
    ([], "xdg/eversource-api"), (["--cache-dir", "mine"], "mine"), (["--no-cache"], None)])
def test_cache_options(fake_client, secrets_dir, monkeypatch, capsys, options, expected):
    monkeypatch.setenv("XDG_CACHE_HOME", "xdg")
    assert cli.main(["--secrets-dir", str(secrets_dir), *options, "accounts"]) == 0
    assert fake_client.cache_dir == (Path(expected) if expected else None)
