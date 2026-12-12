"""Alembic environment, usable from the CLI and from application code."""

from alembic import context
from sqlalchemy import Engine

from sentinelqa.core.config import get_settings
from sentinelqa.storage.database import create_database_engine
from sentinelqa.storage.models import Base


def migrate(engine: Engine) -> None:
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=Base.metadata)
        with context.begin_transaction():
            context.run_migrations()


def run() -> None:
    supplied = context.config.attributes.get("engine")
    if supplied is not None:
        migrate(supplied)
        return
    engine = create_database_engine(get_settings())
    try:
        migrate(engine)
    finally:
        engine.dispose()


if context.is_offline_mode():
    raise RuntimeError("offline migrations are not supported")
run()
