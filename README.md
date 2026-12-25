# eversource

Tools to read usage and electricity rates from Eversource.
This route is unofficial. Eversource does not support it.

## Quick start

You need [uv](https://docs.astral.sh/uv/). Run these commands from the repository root.

1. Put your Eversource username in `.secrets/username` and your password in `.secrets/password`.
2. Find the ID of your town:

   ```bash
   uv run --project packages/eversource-api eversource-api towns Boston
   ```

3. Show your total rate and compare it with your last bill:

   ```bash
   uv run --project packages/eversource-api eversource-api --secrets-dir .secrets \
       rates --town-id <id> --area "Greater Boston"
   ```

The [library README](packages/eversource-api/README.md) describes all commands, the Python interface, the cache, and the limits.

## Layout

| Path | Contents |
|---|---|
| `packages/eversource-api/` | Python library and command-line tool |
| `custom_components/eversource/` | Home Assistant integration. HACS requires this path. |
| `packages/ha-eversource/` | uv project and tests for the integration |
| `docs/` | [Site behavior](docs/findings.md), [decisions](docs/decisions.md), and plans |
| `ruff.toml` | Lint configuration for all components |

## Toolchain

Every component uses [uv](https://docs.astral.sh/uv/) for dependencies, builds, and publishing, and ruff for lint.
Each component is a separate uv project with its own `pyproject.toml`, `uv.lock`, and `.python-version`.
There is no uv workspace, because a workspace resolves all components to one set of versions.

Run these commands from the repository root:

```bash
uv run --directory packages/eversource-api pytest
uv run --directory packages/ha-eversource pytest
uv run --project packages/eversource-api ruff check .
```

The integration tests need Python 3.14 and the Home Assistant test plugin. The command `uv run` installs both on first use.
The statistics tests write real rows to the recorder, so the full run takes about 5 minutes.

To publish the library, change `version` in its `pyproject.toml`, then run:

```bash
uv build packages/eversource-api --out-dir dist
uv publish dist/*
```

## Test data

The fixtures in `packages/eversource-api/tests/fixtures/` hold fake account numbers and invented usage.
Do not commit a live reply. If you copy one into the usage fixtures, run this first:

```bash
python3 packages/eversource-api/scripts/fuzz_fixtures.py
```

The script replaces only the two usage files. Remove account numbers and addresses by hand.

## Home Assistant integration

The [integration README](packages/ha-eversource/README.md) describes the install, the setup, the sensors, and the statistics.

The code is in `custom_components/eversource/`, and its tests are in `packages/ha-eversource/`.
The test project uses the library as a path source, so a change in the library shows up in the tests at once.
The file `manifest.json` requires a published version of `eversource-api`, because Home Assistant installs it from PyPI.

Follow this release order:

1. Change `version` in `packages/eversource-api/pyproject.toml`, and publish the library.
2. Change `requirements` in `manifest.json` to the published version.
3. Change `version` in `manifest.json`, and tag the repository.

Do not commit credentials. Git ignores `.secrets/`.

## License

MIT. See [LICENSE](LICENSE).
