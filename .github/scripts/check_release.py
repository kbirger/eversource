"""Stop a release if its tag or its dependencies are wrong.

Usage: check_release.py api api-v0.2.0
       check_release.py integration v0.1.0
"""

import json
import sys
import tomllib
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LIBRARY = "eversource-api"


def library_version() -> str:
    text = (ROOT / "packages" / LIBRARY / "pyproject.toml").read_text(encoding="utf-8")
    return tomllib.loads(text)["project"]["version"]


def on_pypi(version: str) -> bool:
    try:
        with urllib.request.urlopen(
            f"https://pypi.org/pypi/{LIBRARY}/{version}/json", timeout=30
        ):
            return True
    except urllib.error.HTTPError as err:
        if err.code == 404:
            return False
        raise


def problems(kind: str, tag: str) -> list[str]:
    if kind == "api":
        expected = f"api-v{library_version()}"
        return [] if tag == expected else [f"the tag is {tag}, but pyproject.toml needs {expected}"]

    path = ROOT / "custom_components" / "eversource" / "manifest.json"
    manifest = json.loads(path.read_text(encoding="utf-8"))
    found = []
    expected = f"v{manifest['version']}"
    if tag != expected:
        found.append(f"the tag is {tag}, but manifest.json needs {expected}")
    pins = [r for r in manifest["requirements"] if r.startswith(f"{LIBRARY}==")]
    if len(pins) != 1:
        return [*found, f"manifest.json must pin {LIBRARY} one time with =="]
    pinned = pins[0].partition("==")[2]
    if pinned != library_version():
        # The tests use the library in this repository, not the one on PyPI.
        found.append(f"manifest.json pins {pinned}, but the tests use {library_version()}")
    if not on_pypi(pinned):
        found.append(f"{LIBRARY} {pinned} is not on PyPI. Release the library first")
    return found


def main() -> int:
    if len(sys.argv) != 3 or sys.argv[1] not in ("api", "integration"):
        print(__doc__, file=sys.stderr)
        return 2
    found = problems(sys.argv[1], sys.argv[2])
    for problem in found:
        print(f"::error::{problem}")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
