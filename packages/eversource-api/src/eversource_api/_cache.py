"""JSON files that hold replies from the site, one file for each entry.

The files hold account data, so only the owner can read them. They never hold
the password or a token. A cache problem must never break a request.
"""

import json
import logging
import os
import tempfile
from datetime import datetime
from hashlib import sha256
from pathlib import Path

_LOG = logging.getLogger("eversource_api")


class FileCache:
    def __init__(self, directory: Path) -> None:
        self._directory = Path(directory)

    def _path(self, key: tuple[str, ...]) -> Path:
        digest = sha256(json.dumps(key).encode()).hexdigest()[:24]
        return self._directory / f"{key[0]}-{digest}.json"

    def read(self, key: tuple[str, ...]) -> tuple[datetime, object] | None:
        """Return the time of the fetch and the data, or None."""
        try:
            entry = json.loads(self._path(key).read_text(encoding="utf-8"))
            fetched_at = datetime.fromisoformat(entry["fetched_at"])
            if fetched_at.tzinfo is None:
                return None
            return fetched_at, entry["data"]
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def write(self, key: tuple[str, ...], fetched_at: datetime, data: object) -> None:
        temporary = None
        try:
            self._directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            # mkstemp creates the file with mode 0600. The rename is atomic.
            handle, temporary = tempfile.mkstemp(dir=self._directory, suffix=".tmp")
            with os.fdopen(handle, "w", encoding="utf-8") as file:
                json.dump({"fetched_at": fetched_at.isoformat(), "data": data}, file)
            os.replace(temporary, self._path(key))
        except OSError as err:
            _LOG.warning("cannot write the cache in %s: %s", self._directory, err)
            if temporary is not None:
                Path(temporary).unlink(missing_ok=True)
