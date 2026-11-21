"""Import/configuration smoke check; does not run lifespan or verify provider login."""

import importlib
import os
import sys
from pathlib import Path


def main() -> int:
    repo_root = Path(__file__).resolve().parent.parent
    if str(repo_root) not in sys.path:
        sys.path.insert(0, str(repo_root))

    os.environ.setdefault("ANAM_ENV", "test")
    os.environ.setdefault("ANAM_USE_DIRECT_API", "false")
    os.environ.setdefault("ANAM_PUBLIC_URL", "http://localhost:8790")
    os.environ.setdefault("SITE_URL", "http://localhost:8790")
    os.environ.setdefault("DISCORD_CLIENT_ID", "")
    os.environ.setdefault("DISCORD_CLIENT_SECRET", "")
    os.environ.setdefault("ALLOWED_DISCORD_IDS", "")
    # This check blanks the Discord login on purpose, so it has to say so:
    # the server refuses to start without auth unless ANAM_ALLOW_NO_AUTH is set.
    os.environ.setdefault("ANAM_ALLOW_NO_AUTH", "1")
    # Importing server.py sets up (and may rotate) the log under DATA_DIR. Point
    # that at a throwaway folder so a smoke check never touches the real
    # data/logs/anam.log, the way tests/conftest.py already does for the tests.
    import tempfile

    os.environ.setdefault("ANAM_DATA_DIR", tempfile.mkdtemp(prefix="anam-smoke-"))

    config = importlib.import_module("config")
    server = importlib.import_module("server")

    report = config.validate_runtime_config()
    assert report["errors"] == [], report["errors"]
    assert config.USE_DIRECT_API is False
    assert getattr(server, "app", None) is not None
    print("smoke_startup_ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
