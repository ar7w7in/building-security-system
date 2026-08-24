import argparse

from sqlalchemy import select
from sqlalchemy.orm import Session
from twilio.base.exceptions import TwilioRestException
from twilio.rest import Client

from app.audit import record_event
from app.config import Settings, get_settings
from app.database import SessionLocal
from app.models import Building, Resident, Unit


def trigger_test_call(
    db: Session,
    settings: Settings,
    *,
    building_id: int,
    buzzer_code: str,
    twilio_client=None,
):
    """Simulate a local buzzer-code event by asking Twilio to call its resident."""
    if not settings.twilio_account_sid or not settings.twilio_auth_token:
        raise ValueError("TWILIO_ACCOUNT_SID and TWILIO_AUTH_TOKEN must be set")
    if not settings.public_base_url.startswith("https://"):
        raise ValueError("PUBLIC_BASE_URL must be the public HTTPS ngrok URL")

    building = db.get(Building, building_id)
    if building is None:
        raise ValueError(f"building {building_id} does not exist")
    unit = db.scalar(
        select(Unit).where(
            Unit.building_id == building_id,
            Unit.buzzer_code == buzzer_code.strip(),
        )
    )
    if unit is None:
        raise ValueError(
            f"buzzer code {buzzer_code!r} is not configured for building {building_id}"
        )
    resident = db.scalar(
        select(Resident)
        .where(Resident.unit_id == unit.id, Resident.active.is_(True))
        .order_by(Resident.call_priority, Resident.id)
        .limit(1)
    )
    if resident is None:
        raise ValueError(f"buzzer code {buzzer_code!r} has no active resident")

    client = twilio_client or Client(settings.twilio_account_sid, settings.twilio_auth_token)
    callback_url = (
        f"{settings.public_base_url}/voice/whisper"
        f"?building_id={building.id}&unit_id={unit.id}"
    )
    call = client.calls.create(
        to=resident.phone_number,
        from_=building.twilio_number,
        url=callback_url,
        method="POST",
    )
    record_event(
        db,
        "local_test_triggered",
        call.sid,
        building_id=building.id,
        unit_id=unit.id,
        payload={"buzzer_code": unit.buzzer_code, "resident_id": resident.id},
    )
    db.commit()
    return call, building, unit, resident


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Pass a buzzer code to the local dev system and place its Twilio test call"
    )
    parser.add_argument("buzzer_code", help="configured buzzer code, for example 5080")
    parser.add_argument("--building-id", type=int, default=1)
    args = parser.parse_args()

    try:
        with SessionLocal() as db:
            call, building, unit, resident = trigger_test_call(
                db,
                get_settings(),
                building_id=args.building_id,
                buzzer_code=args.buzzer_code,
            )
    except (ValueError, TwilioRestException) as exc:
        parser.error(str(exc))

    print(f"Test call started: {call.sid}")
    print(f"  Code: {unit.buzzer_code}")
    print(f"  From: {building.twilio_number}")
    print(f"  To:   {resident.phone_number}")
    print("Answer the call, then press 9 to test the MQTT unlock simulator.")


if __name__ == "__main__":
    main()
