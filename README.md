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
| `docs/` | [Site behavior](docs/findings.md), [decisions](docs/decisions.md), and plans |
| `ruff.toml` | Lint configuration for all components |

## Toolchain

Every component uses [uv](https://docs.astral.sh/uv/) for dependencies, builds, and publishing, and ruff for lint.
Each component is a separate uv project with its own `pyproject.toml`, `uv.lock`, and `.python-version`.
There is no uv workspace, because a workspace resolves all components to one set of versions.

Run these commands from the repository root:

```bash
uv run --directory packages/eversource-api pytest
uv run --project packages/eversource-api ruff check .
```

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

## Add the Home Assistant integration

The integration does not exist yet.

1. Put the integration code in `custom_components/eversource/`. HACS requires this path.
2. Put its uv project and tests in `packages/ha-eversource/`.
3. For local development, add the library as a path source in that project:
   `eversource-api = { path = "../eversource-api", editable = true }`.
4. In `manifest.json`, require a published version of `eversource-api`. Publish the library first.

Do not commit credentials. Git ignores `.secrets/`.

## License

MIT. See [LICENSE](LICENSE).
