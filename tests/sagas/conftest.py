from collections.abc import Iterator

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session, sessionmaker

import app.sagas.models  # noqa: F401  registers saga tables
from app.db.session import Base


@pytest.fixture
def session_factory(tmp_path) -> Iterator[sessionmaker[Session]]:
    # File-backed so separate sessions get separate connections and real transaction isolation.
    engine = create_engine(f"sqlite+pysqlite:///{tmp_path / 'saga.db'}")

    @event.listens_for(engine, "connect")
    def _enable_foreign_keys(connection, _record) -> None:
        connection.execute("PRAGMA foreign_keys=ON")

    Base.metadata.create_all(engine)
    yield sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    engine.dispose()


@pytest.fixture
def payload() -> dict:
    return {
        "device_id": "RTR-SAGA-01", "name": "Edge router", "device_type": "router",
        "ip_address": "10.20.30.40", "location": "DC-1", "offline_threshold_seconds": 120,
    }
