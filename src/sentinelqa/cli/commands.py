"""Command line entry point. Evaluation commands arrive with Phase 2."""

import argparse
from collections.abc import Sequence

from sentinelqa.core.config import get_settings
from sentinelqa.storage.database import create_database_engine, upgrade_database


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="sentinelqa")
    groups = parser.add_subparsers(dest="group", required=True)
    database = groups.add_parser("db", help="database maintenance")
    actions = database.add_subparsers(dest="action", required=True)
    actions.add_parser("upgrade", help="apply migrations")
    parser.parse_args(argv)

    engine = create_database_engine(get_settings())
    upgrade_database(engine)
    engine.dispose()
    print("database is up to date")
    return 0
