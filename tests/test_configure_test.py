import pytest
from sqlalchemy import select

from app.configure_test import configure_test
from app.models import Building, Resident, Unit


def test_configure_test_updates_live_mapping(app_bundle):
    _, session_factory, _ = app_bundle

    with session_factory() as db:
        building, unit, resident = configure_test(
            db,
            building_id=1,
            twilio_number="+14165550100",
            resident_number="+14165550111",
            buzzer_code="2468",
        )

        assert building.twilio_number == "+14165550100"
        assert unit.label == "2468"
        assert unit.buzzer_code == "2468"
        assert resident.phone_number == "+14165550111"
        assert resident.active is True
        assert db.scalar(select(Building).where(Building.twilio_number == "+14165550100"))
        assert db.scalar(select(Unit).where(Unit.buzzer_code == "2468"))
        assert db.scalar(select(Resident).where(Resident.phone_number == "+14165550111"))


@pytest.mark.parametrize(
    ("twilio_number", "resident_number", "buzzer_code", "message"),
    [
        ("4165550100", "+14165550111", "2468", "E.164"),
        ("+14165550100", "4165550111", "2468", "E.164"),
        ("+14165550100", "+14165550111", "123", "exactly 4 digits"),
        ("+14165550100", "+14165550111", "0000", "concierge code"),
    ],
)
def test_configure_test_validates_inputs(
    app_bundle, twilio_number, resident_number, buzzer_code, message
):
    _, session_factory, _ = app_bundle

    with session_factory() as db, pytest.raises(ValueError, match=message):
        configure_test(
            db,
            building_id=1,
            twilio_number=twilio_number,
            resident_number=resident_number,
            buzzer_code=buzzer_code,
        )
