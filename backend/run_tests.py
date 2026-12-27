"""Run the community test suite without loading a developer's .env or starting services."""

import os
from pathlib import Path
import secrets
import sys
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parent


def offline(event, args):
    if event in {"socket.connect", "socket.getaddrinfo", "socket.bind", "subprocess.Popen"}:
        raise RuntimeError(f"Unexpected external I/O in an offline test ({event})")


def run():
    sys.addaudithook(offline)
    with TemporaryDirectory() as work_dir:
        previous = Path.cwd()
        try:
            os.chdir(work_dir)
            for name in list(os.environ):
                if name not in {"PATH", "SYSTEMROOT", "WINDIR", "LANG", "LC_ALL"}:
                    del os.environ[name]
            os.environ.update(
                HOME=work_dir,
                USERPROFILE=work_dir,
                DATABASE_URL="postgresql+asyncpg://127.0.0.1:1/mdos_offline_tests",
                SECRET_KEY=secrets.token_urlsafe(48),
                SETTINGS_ENCRYPTION_KEY=secrets.token_urlsafe(48),
                ENABLE_LOCAL_SOURCES="false",
            )

            from alembic.config import Config
            from alembic.script import ScriptDirectory
            from app.main import app

            migrations = ScriptDirectory.from_config(Config(str(ROOT / "alembic.ini")))
            if len(migrations.get_heads()) != 1:
                raise RuntimeError("Expected one Alembic head")
            print("Alembic revisions", len(list(migrations.walk_revisions())))
            print("OpenAPI paths", len(app.openapi()["paths"]))
            suite = unittest.defaultTestLoader.discover(str(ROOT / "tests"))
            result = unittest.TextTestRunner().run(suite)
            return 0 if result.wasSuccessful() else 1
        finally:
            os.chdir(previous)


if __name__ == "__main__":
    raise SystemExit(run())
