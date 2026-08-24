from typing import Any

from sqlalchemy.orm import Session

from app.models import CallEvent


def record_event(
    db: Session,
    event_type: str,
    call_sid: str | None,
    *,
    building_id: int | None = None,
    unit_id: int | None = None,
    payload: dict[str, Any] | None = None,
    idempotency_key: str | None = None,
) -> CallEvent:
    event = CallEvent(
        call_sid=call_sid or "unknown",
        building_id=building_id,
        unit_id=unit_id,
        event_type=event_type,
        payload=payload or {},
        idempotency_key=idempotency_key,
    )
    db.add(event)
    return event
