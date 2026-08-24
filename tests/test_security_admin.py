from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from twilio.request_validator import RequestValidator

from app.config import Settings
from app.database import Base
from app.main import create_app
from app.models import CallEvent
from tests.conftest import FakeMQTT


def test_twilio_signature_is_required_and_validated():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    settings = Settings(
        database_url="sqlite://",
        twilio_auth_token="auth-secret",
        public_base_url="http://testserver",
        validate_twilio_signatures=True,
        mqtt_enabled=False,
        admin_api_key="admin",
    )
    app = create_app(
        settings=settings,
        session_factory=sessions,
        database_engine=engine,
        mqtt_service=FakeMQTT(),
    )
    body = {"CallSid": "CAsigned", "To": "+14165559999"}
    signature = RequestValidator("auth-secret").compute_signature(
        "http://testserver/voice/incoming", body
    )
    with TestClient(app) as client:
        rejected = client.post("/voice/incoming", data=body)
        accepted = client.post(
            "/voice/incoming", data=body, headers={"X-Twilio-Signature": signature}
        )

    assert rejected.status_code == 403
    assert accepted.status_code == 200
    with sessions() as db:
        assert (
            db.scalar(select(CallEvent).where(CallEvent.event_type == "signature_rejected"))
            is not None
        )
    engine.dispose()


def test_signature_covers_query_string():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine)
    settings = Settings(
        database_url="sqlite://",
        twilio_auth_token="auth-secret",
        public_base_url="http://testserver",
        validate_twilio_signatures=True,
        mqtt_enabled=False,
        admin_api_key="admin",
    )
    app = create_app(
        settings=settings,
        session_factory=sessions,
        database_engine=engine,
        mqtt_service=FakeMQTT(),
    )
    body = {"CallSid": "CAquery", "Digits": "1"}
    valid_url = "http://testserver/voice/code?building_id=1&attempt=1"
    signature = RequestValidator("auth-secret").compute_signature(valid_url, body)
    with TestClient(app) as client:
        tampered = client.post(
            "/voice/code?building_id=2&attempt=1",
            data=body,
            headers={"X-Twilio-Signature": signature},
        )
    assert tampered.status_code == 403
    engine.dispose()


def test_admin_requires_key_and_crud_validates_policy(client):
    assert client.get("/admin/buildings").status_code == 401
    headers = {"X-Admin-Key": "test-admin-key"}
    listed = client.get("/admin/buildings", headers=headers)
    assert listed.status_code == 200
    assert len(listed.json()) == 3

    building = client.post(
        "/admin/buildings",
        headers=headers,
        json={
            "name": "Test Tower",
            "twilio_number": "+14165550400",
            "policy": {
                "code_length": 4,
                "concierge_code": "8888",
                "unlock_digit": "6",
                "talk_digit": "4",
            },
        },
    )
    assert building.status_code == 201
    building_id = building.json()["id"]

    bad_unit = client.post(
        "/admin/units",
        headers=headers,
        json={
            "building_id": building_id,
            "label": "10",
            "buzzer_code": "8888",
            "grants": ["door.main"],
        },
    )
    assert bad_unit.status_code == 422

    unit = client.post(
        "/admin/units",
        headers=headers,
        json={
            "building_id": building_id,
            "label": "10",
            "buzzer_code": "0010",
            "grants": ["door.main"],
        },
    )
    assert unit.status_code == 201

    resident = client.post(
        "/admin/residents",
        headers=headers,
        json={
            "unit_id": unit.json()["id"],
            "name": "Test Resident",
            "phone_number": "+14165550401",
            "call_priority": 1,
        },
    )
    assert resident.status_code == 201
    deleted = client.delete(f"/admin/residents/{resident.json()['id']}", headers=headers)
    assert deleted.status_code == 204
