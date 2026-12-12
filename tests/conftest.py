"""Shared fixtures. Every test is isolated from real credentials and the network."""

import socket
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Engine

from sentinelqa.core.config import Settings
from sentinelqa.storage.database import create_database_engine, upgrade_database


@pytest.fixture(autouse=True)
def isolate(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    for name in Settings.model_fields:
        monkeypatch.delenv(name.upper(), raising=False)
    monkeypatch.chdir(tmp_path)  # so a developer's .env is never read

    real_connect = socket.socket.connect

    def guarded(sock: socket.socket, address: Any) -> None:
        if not (isinstance(address, tuple) and address[0] in {"127.0.0.1", "::1"}):
            raise RuntimeError("tests must not open network connections")
        real_connect(sock, address)

    monkeypatch.setattr(socket.socket, "connect", guarded)


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(_env_file=None, database_url=f"sqlite:///{tmp_path / 'test.db'}")


@pytest.fixture
def engine(settings: Settings) -> Iterator[Engine]:
    engine = create_database_engine(settings)
    upgrade_database(engine)
    yield engine
    engine.dispose()
