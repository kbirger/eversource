import importlib.util
import json
import shutil
from pathlib import Path

SCRIPT = Path(__file__).parents[1] / "scripts" / "fuzz_fixtures.py"
FIXTURES = Path(__file__).parent / "fixtures"
NAMES = ("usage_electric.json", "usage_gas.json")
PRIVATE = ("usageCharge", "usageConsumption", "averageDailyTemperature", "usageEndDate")


def fuzz(directory):
    spec = importlib.util.spec_from_file_location("fuzz_fixtures", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.fuzz(directory)


def test_fuzzed_values_do_not_depend_on_the_input(tmp_path):
    first, second = tmp_path / "a", tmp_path / "b"
    for directory, marker in ((first, 111.0), (second, 999.0)):
        directory.mkdir()
        for name in NAMES:
            data = json.loads((FIXTURES / name).read_text())
            for period in data["usageDetails"]:
                period.update({key: marker for key in PRIVATE[:3]})
                period["usageEndDate"] = "1999-01-01T00:00:00"
            (directory / name).write_text(json.dumps(data))
        fuzz(directory)
    for name in NAMES:
        assert (first / name).read_bytes() == (second / name).read_bytes()


def test_the_committed_fixtures_are_fuzzed(tmp_path):
    for name in NAMES:
        shutil.copy(FIXTURES / name, tmp_path / name)
    fuzz(tmp_path)
    for name in NAMES:
        assert (tmp_path / name).read_bytes() == (FIXTURES / name).read_bytes()
