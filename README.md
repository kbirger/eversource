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
| `.github/` | Checks for each push, and the two release workflows |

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

GitHub Actions runs the same commands for each push to a branch.
It also validates the integration with hassfest, the Home Assistant validator, and builds both packages.

## Release

A tag starts a release. The release runs all checks again and publishes only if they pass.

| Tag | Result |
|---|---|
| `api-v<version>` | Publishes `eversource-api` to PyPI |
| `v<version>` | Creates a GitHub release with `eversource.zip`, which HACS installs |

Before the first library release, add a pending trusted publisher in your PyPI account.
Use the project `eversource-api`, the owner `kbirger`, the repository `eversource`, and the workflow `release-api.yml`.
Leave the environment empty. GitHub then needs no PyPI token.

To release the library, follow these steps:

1. Set the version and update both lock files:

   ```bash
   uv version --project packages/eversource-api <version>
   uv lock --project packages/ha-eversource
   ```

2. Commit and push the change to `main`.
3. Push the tag `api-v<version>`.

To release the integration, follow these steps:

1. If the integration needs a new library version, release the library first. Then change `requirements` in `manifest.json`.
2. Change `version` in `manifest.json`.
3. Commit and push the change to `main`.
4. Push the tag `v<version>`.

The release stops if the tag and the version differ, or if the required library version is not on PyPI.
HACS can install only from a public repository. While the repository is private, GitHub Actions skips the HACS check.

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
See [Release](#release) for the order of the two releases.

Do not commit credentials. Git ignores `.secrets/`.

## License

MIT. See [LICENSE](LICENSE).
