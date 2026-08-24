from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import Base, SessionLocal, engine
from app.models import Building, Resident, Unit

DEMO_BUILDINGS = [
    {
        "name": "Maple House",
        "twilio_number": "+14165550100",
        "concierge_number": "+14165550900",
        "address": "100 Maple Street, Toronto, ON",
        "policy": {
            "code_length": 4,
            "concierge_code": "0000",
            "unlock_digit": "9",
            "talk_digit": "1",
            "ring_timeout": 15,
            "max_failed_codes": 3,
            "max_failed_codes_per_hour": 30,
            "unlock_duration_ms": 5000,
        },
        "unit": {
            "label": "402",
            "buzzer_code": "0402",
            "grants": ["door.main", "elevator.floor.4"],
        },
        "residents": [
            {"name": "Demo Resident A", "phone_number": "+14165550101", "call_priority": 1},
            {"name": "Demo Resident B", "phone_number": "+14165550102", "call_priority": 2},
        ],
    },
    {
        "name": "Harbour Court",
        "twilio_number": "+14165550200",
        "concierge_number": "+14165550901",
        "address": "200 Harbour Street, Toronto, ON",
        "policy": {
            "code_length": 4,
            "concierge_code": "9999",
            "unlock_digit": "5",
            "talk_digit": "2",
            "ring_timeout": 20,
            "max_failed_codes": 4,
            "max_failed_codes_per_hour": 40,
            "unlock_duration_ms": 4000,
        },
        "unit": {
            "label": "1103",
            "buzzer_code": "1103",
            "grants": ["door.main", "elevator.floor.11"],
        },
        "residents": [
            {"name": "Demo Resident C", "phone_number": "+14165550201", "call_priority": 1}
        ],
    },
    {
        "name": "Cedar Place",
        "twilio_number": "+14165550300",
        "concierge_number": None,
        "address": "300 Cedar Avenue, Toronto, ON",
        "policy": {
            "code_length": 5,
            "concierge_code": "77777",
            "unlock_digit": "8",
            "talk_digit": "3",
            "ring_timeout": 12,
            "max_failed_codes": 3,
            "max_failed_codes_per_hour": 25,
            "unlock_duration_ms": 3500,
        },
        "unit": {
            "label": "PH1",
            "buzzer_code": "12001",
            "grants": ["door.main", "elevator.penthouse"],
        },
        "residents": [
            {"name": "Demo Resident D", "phone_number": "+14165550301", "call_priority": 1}
        ],
    },
]


def seed_demo(db: Session) -> bool:
    if db.scalar(select(Building.id).limit(1)) is not None:
        return False
    for item in DEMO_BUILDINGS:
        building = Building(
            name=item["name"],
            twilio_number=item["twilio_number"],
            concierge_number=item["concierge_number"],
            address=item["address"],
            policy=item["policy"],
        )
        unit_data = item["unit"]
        unit = Unit(
            label=unit_data["label"],
            buzzer_code=unit_data["buzzer_code"],
            grants=unit_data["grants"],
        )
        unit.residents = [Resident(**resident) for resident in item["residents"]]
        building.units = [unit]
        db.add(building)
    db.commit()
    return True


def main() -> None:
    Base.metadata.create_all(engine)
    with SessionLocal() as db:
        created = seed_demo(db)
    print(
        "Demo buildings created."
        if created
        else "Database already contains buildings; no changes made."
    )


if __name__ == "__main__":
    main()
