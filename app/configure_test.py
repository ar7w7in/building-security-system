import argparse

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import SessionLocal
from app.models import Building, Resident, Unit
from app.policy import load_policy
from app.schemas import require_e164


def configure_test(
    db: Session,
    *,
    building_id: int,
    twilio_number: str,
    resident_number: str,
    buzzer_code: str,
) -> tuple[Building, Unit, Resident]:
    """Update the first test unit and its primary resident for one building."""
    twilio_number = require_e164(twilio_number.strip())
    resident_number = require_e164(resident_number.strip())
    buzzer_code = buzzer_code.strip()

    building = db.get(Building, building_id)
    if building is None:
        raise ValueError(f"building {building_id} does not exist")

    unit = db.scalar(
        select(Unit).where(Unit.building_id == building_id).order_by(Unit.id).limit(1)
    )
    if unit is None:
        raise ValueError(f"building {building_id} does not have a unit")

    policy = load_policy(building.policy)
    if not buzzer_code.isdigit() or len(buzzer_code) != policy.code_length:
        raise ValueError(f"buzzer code must contain exactly {policy.code_length} digits")
    if buzzer_code == policy.concierge_code:
        raise ValueError("buzzer code cannot equal the building concierge code")

    resident = db.scalar(
        select(Resident)
        .where(Resident.unit_id == unit.id)
        .order_by(Resident.call_priority, Resident.id)
        .limit(1)
    )
    if resident is None:
        resident = Resident(
            unit_id=unit.id,
            name="Primary Resident",
            phone_number=resident_number,
            call_priority=1,
            active=True,
        )
        db.add(resident)
    else:
        resident.phone_number = resident_number
        resident.active = True

    building.twilio_number = twilio_number
    unit.label = buzzer_code
    unit.buzzer_code = buzzer_code
    db.commit()
    db.refresh(building)
    db.refresh(unit)
    db.refresh(resident)
    return building, unit, resident


def _prompt(label: str, current: str) -> str:
    value = input(f"{label} [{current}]: ").strip()
    return value or current


def main() -> None:
    parser = argparse.ArgumentParser(description="Change the live test call configuration")
    parser.add_argument("--building-id", type=int, default=1)
    parser.add_argument("--twilio-number")
    parser.add_argument("--resident-number")
    parser.add_argument("--code")
    args = parser.parse_args()

    with SessionLocal() as db:
        building = db.get(Building, args.building_id)
        if building is None:
            parser.error(f"building {args.building_id} does not exist")
        unit = db.scalar(
            select(Unit)
            .where(Unit.building_id == args.building_id)
            .order_by(Unit.id)
            .limit(1)
        )
        if unit is None:
            parser.error(f"building {args.building_id} does not have a unit")
        resident = db.scalar(
            select(Resident)
            .where(Resident.unit_id == unit.id)
            .order_by(Resident.call_priority, Resident.id)
            .limit(1)
        )
        if resident is None and args.resident_number is None:
            parser.error("--resident-number is required because the unit has no resident")

        twilio_number = args.twilio_number or _prompt("Twilio number", building.twilio_number)
        resident_number = args.resident_number or _prompt(
            "Resident number", resident.phone_number if resident else ""
        )
        buzzer_code = args.code or _prompt("Buzzer code", unit.buzzer_code)

        try:
            building, unit, resident = configure_test(
                db,
                building_id=args.building_id,
                twilio_number=twilio_number,
                resident_number=resident_number,
                buzzer_code=buzzer_code,
            )
        except ValueError as exc:
            parser.error(str(exc))

    print("Test configuration saved:")
    print(f"  Twilio number:  {building.twilio_number}")
    print(f"  Buzzer code:    {unit.buzzer_code}")
    print(f"  Resident number: {resident.phone_number}")


if __name__ == "__main__":
    main()
