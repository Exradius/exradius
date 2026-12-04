"""``exradius``: what the installation's own pods run besides the api, the worker and the runner.

    exradius migrate                # alembic upgrade head, one process at a time (init containers)
    exradius rotate-key             # re-encrypt stored secrets with the primary key
    exradius generate-key           # a new EXRADIUS_SECRET_KEY

Tasks, answers and cancels are not sent from here: they come from the panel and from bridges
(docs/integration-api.md).
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path


def generate_key(_: argparse.Namespace) -> None:
    from exradius.crypto import generate_secret_key

    print(generate_secret_key())


async def rotate_key(_: argparse.Namespace) -> None:
    """Re-encrypts every stored secret with ``EXRADIUS_SECRET_KEY``, decrypting with it or a
    key in ``EXRADIUS_SECRET_KEY_PREVIOUS`` (docs/kubernetes.md §10.1). Prints counts only."""
    from exradius.config import get_settings
    from exradius.crypto import SecretBox
    from exradius.db import make_engine, make_session_factory
    from exradius.key_rotation import rotate_encrypted

    settings = get_settings()
    try:
        box = SecretBox(settings.secret_key, settings.previous_secret_keys)
    except RuntimeError as exc:
        sys.exit(str(exc))
    engine = make_engine(settings.database_url)
    try:
        async with make_session_factory(engine)() as session, session.begin():
            counts = await rotate_encrypted(session, box)
    except RuntimeError as exc:
        sys.exit(f"nothing was changed: {exc}")
    finally:
        await engine.dispose()
    for name, count in counts.items():
        print(f"{name}: {count}")
    print("every stored secret is encrypted with EXRADIUS_SECRET_KEY", file=sys.stderr)


MIGRATION_LOCK = 0x6578726164697573  # "exradius"


async def migrate(_: argparse.Namespace) -> None:
    """``alembic upgrade head`` under a Postgres advisory lock, so the api's and the worker's
    init containers can both run it (docs/kubernetes.md §16)."""
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import text

    from exradius import models
    from exradius.config import get_settings
    from exradius.db import make_engine

    settings = get_settings()
    config = Config()
    config.set_main_option("script_location", str(Path(models.__file__).parent / "migrations"))
    engine = make_engine(settings.database_url)
    postgres = engine.dialect.name == "postgresql"
    try:
        async with engine.connect() as connection:
            if postgres:
                await connection.execute(text("SELECT pg_advisory_lock(:key)"), {"key": MIGRATION_LOCK})
                await connection.commit()
            try:
                # env.py runs its own event loop: in a thread of its own.
                await asyncio.to_thread(command.upgrade, config, "head")
            finally:
                if postgres:
                    await connection.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": MIGRATION_LOCK})
                    await connection.commit()
    finally:
        await engine.dispose()
    print("database is at the latest migration", file=sys.stderr)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="exradius")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("generate-key", help="print a new EXRADIUS_SECRET_KEY")
    p.set_defaults(func=generate_key)

    p = sub.add_parser("rotate-key", help="re-encrypt stored secrets with EXRADIUS_SECRET_KEY")
    p.set_defaults(func=rotate_key)

    p = sub.add_parser("migrate", help="bring the database to the latest migration")
    p.set_defaults(func=migrate)

    args = parser.parse_args(argv)
    result = args.func(args)
    if asyncio.iscoroutine(result):
        try:
            asyncio.run(result)
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
