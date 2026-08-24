from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.config import Settings
from app.mqtt import MQTTService


class PublishResult:
    rc = 0


class StubClient:
    def __init__(self):
        self.calls = []

    def publish(self, topic, payload, qos, retain):
        self.calls.append((topic, payload, qos, retain))
        return PublishResult()


def test_access_request_is_qos_one_and_never_retained():
    engine = create_engine("sqlite://")
    sessions = sessionmaker(bind=engine)
    service = MQTTService(Settings(mqtt_enabled=True, validate_twilio_signatures=False), sessions)
    stub = StubClient()
    service.client = stub

    result = service.publish_grant(
        building_id=7,
        call_sid="CAmqtt",
        unit_label="402",
        grants=["door.main"],
        duration_ms=5000,
        request_id="stable-id",
    )

    topic, payload, qos, retain = stub.calls[0]
    assert topic == "building/7/access/request"
    assert '"request_id":"stable-id"' in payload
    assert qos == 1
    assert retain is False
    assert result["request_id"] == "stable-id"
    engine.dispose()
