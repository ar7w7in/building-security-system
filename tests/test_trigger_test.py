from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.config import Settings
from app.models import CallEvent
from app.trigger_test import trigger_test_call


class FakeCalls:
    def __init__(self):
        self.created = []

    def create(self, **kwargs):
        self.created.append(kwargs)
        return SimpleNamespace(sid="CAlocaltest")


class FakeTwilioClient:
    def __init__(self):
        self.calls = FakeCalls()


def test_trigger_test_call_passes_code_to_twilio_flow(app_bundle):
    _, session_factory, _ = app_bundle
    settings = Settings(
        twilio_account_sid="ACtest",
        twilio_auth_token="token",
        public_base_url="https://example.ngrok.app",
    )
    twilio = FakeTwilioClient()

    with session_factory() as db:
        call, building, unit, resident = trigger_test_call(
            db,
            settings,
            building_id=1,
            buzzer_code="0402",
            twilio_client=twilio,
        )

        assert call.sid == "CAlocaltest"
        assert building.twilio_number == "+14165550100"
        assert unit.buzzer_code == "0402"
        assert resident.phone_number == "+14165550101"
        assert twilio.calls.created == [
            {
                "to": "+14165550101",
                "from_": "+14165550100",
                "url": "https://example.ngrok.app/voice/whisper?building_id=1&unit_id=1",
                "method": "POST",
            }
        ]
        event = db.scalar(select(CallEvent).where(CallEvent.event_type == "local_test_triggered"))
        assert event.call_sid == "CAlocaltest"
        assert event.payload["buzzer_code"] == "0402"


def test_trigger_test_call_rejects_unknown_code(app_bundle):
    _, session_factory, _ = app_bundle
    settings = Settings(
        twilio_account_sid="ACtest",
        twilio_auth_token="token",
        public_base_url="https://example.ngrok.app",
    )

    with session_factory() as db, pytest.raises(ValueError, match="not configured"):
        trigger_test_call(
            db,
            settings,
            building_id=1,
            buzzer_code="9998",
            twilio_client=FakeTwilioClient(),
        )
