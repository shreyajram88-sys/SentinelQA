"""Engine and migration helpers."""

from pathlib import Path
from typing import Any

from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, create_engine, event, make_url

from sentinelqa.core.config import Settings

MIGRATIONS = Path(__file__).parent / "migrations"


def create_database_engine(settings: Settings) -> Engine:
    url = make_url(settings.database_url)
    options: dict[str, Any] = {}
    is_sqlite = url.get_backend_name() == "sqlite"
    if is_sqlite:
        if url.database and url.database != ":memory:":
            Path(url.database).parent.mkdir(parents=True, exist_ok=True)
    else:
        options = {
            "pool_size": settings.database_pool_size,
            "pool_timeout": settings.database_pool_timeout_seconds,
            "pool_pre_ping": True,
        }
    # hide_parameters: error messages must not repeat dataset or response content.
    engine = create_engine(url, hide_parameters=True, **options)
    if is_sqlite:

        @event.listens_for(engine, "connect")
        def enable_foreign_keys(connection: Any, _record: Any) -> None:
            connection.execute("PRAGMA foreign_keys=ON")

    return engine


def alembic_config(engine: Engine) -> Config:
    config = Config()
    config.set_main_option("script_location", str(MIGRATIONS).replace("%", "%%"))
    config.attributes["engine"] = engine
    return config


def upgrade_database(engine: Engine, revision: str = "head") -> None:
    command.upgrade(alembic_config(engine), revision)
