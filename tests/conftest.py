from collections.abc import Generator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import Settings
from app.database import Base
from app.main import create_app
from app.seed import seed_demo


class FakeMQTT:
    def __init__(self):
        self.published = []

    def start(self):
        pass

    def stop(self):
        pass

    def publish_grant(self, **payload):
        result = {
            "request_id": payload.pop("request_id"),
            "expires_at": "2026-08-24T14:03:12Z",
            **payload,
        }
        self.published.append(result)
        return result


@pytest.fixture
def app_bundle() -> Generator:
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    with session_factory() as db:
        seed_demo(db)
    settings = Settings(
        database_url="sqlite://",
        public_base_url="http://testserver",
        validate_twilio_signatures=False,
        mqtt_enabled=False,
        admin_api_key="test-admin-key",
    )
    mqtt = FakeMQTT()
    app = create_app(
        settings=settings,
        session_factory=session_factory,
        database_engine=engine,
        mqtt_service=mqtt,
    )
    with TestClient(app) as client:
        yield client, session_factory, mqtt
    engine.dispose()


@pytest.fixture
def client(app_bundle):
    return app_bundle[0]
