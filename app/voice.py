from datetime import UTC, datetime, timedelta
from urllib.parse import urlencode
from uuid import NAMESPACE_URL, uuid5

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import Response
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from twilio.twiml.voice_response import Dial, Gather, VoiceResponse

from app.audit import record_event
from app.database import get_db
from app.models import Building, CallEvent, Resident, Unit
from app.policy import load_policy

router = APIRouter(prefix="/voice", tags=["voice"])
FAILED_DIAL_STATUSES = {"busy", "failed", "no-answer", "canceled"}


def xml(response: VoiceResponse, status_code: int = 200) -> Response:
    return Response(str(response), status_code=status_code, media_type="application/xml")


def voice_url(request: Request, path: str, **params) -> str:
    base = request.app.state.settings.public_base_url
    query = urlencode(params)
    return f"{base}{path}" + (f"?{query}" if query else "")


def call_sid(form) -> str:
    return form.get("ParentCallSid") or form.get("CallSid") or "unknown"


def scoped_unit(db: Session, building_id: int, unit_id: int) -> Unit | None:
    return db.scalar(select(Unit).where(Unit.id == unit_id, Unit.building_id == building_id))


def unavailable(message: str = "This entry system is unavailable.", status_code: int = 200):
    response = VoiceResponse()
    response.say(message)
    response.hangup()
    return xml(response, status_code)


def prompt_for_code(
    request: Request, building: Building, attempt: int, message: str | None = None
) -> VoiceResponse:
    policy = load_policy(building.policy)
    response = VoiceResponse()
    if message:
        response.say(message)
    gather = Gather(
        input="dtmf",
        num_digits=policy.code_length,
        timeout=policy.gather_timeout,
        action_on_empty_result=True,
        action=voice_url(
            request,
            "/voice/code",
            building_id=building.id,
            attempt=attempt,
        ),
        method="POST",
    )
    gather.say(f"Enter the {policy.code_length} digit unit code.")
    response.append(gather)
    return response


def forward_physical_buzzer(db: Session, building: Building, sid: str) -> Response:
    """Bridge a physical entry-panel call so its DTMF unlock digit passes through."""
    policy = load_policy(building.policy)
    resident = db.scalar(
        select(Resident)
        .join(Unit, Resident.unit_id == Unit.id)
        .where(Unit.building_id == building.id, Resident.active.is_(True))
        .order_by(Resident.call_priority, Resident.id)
        .limit(1)
    )
    if resident is None:
        record_event(db, "resident_chain_exhausted", sid, building_id=building.id)
        db.commit()
        return unavailable("Nobody is available. Goodbye.")

    record_event(
        db,
        "physical_buzzer_forwarded",
        sid,
        building_id=building.id,
        unit_id=resident.unit_id,
        payload={"resident_id": resident.id},
    )
    db.commit()
    response = VoiceResponse()
    dial = Dial(
        caller_id=building.twilio_number,
        timeout=policy.ring_timeout,
        answer_on_bridge=True,
    )
    # Do not attach a whisper/Gather URL here. Once bridged, resident DTMF must reach
    # the physical entry panel unchanged so that the panel itself handles unlocking.
    dial.number(resident.phone_number)
    response.append(dial)
    return xml(response)


@router.post("/incoming")
async def incoming(request: Request, db: Session = Depends(get_db)):
    form = await request.form()
    sid = call_sid(form)
    to_number = str(form.get("To", ""))
    building = db.scalar(select(Building).where(Building.twilio_number == to_number))
    if building is None:
        record_event(db, "unknown_destination", sid, payload={"to": to_number})
        db.commit()
        return unavailable("This number is not configured.")
    record_event(db, "incoming_call", sid, building_id=building.id)
    db.commit()
    if load_policy(building.policy).direct_forward:
        return forward_physical_buzzer(db, building, sid)
    return xml(prompt_for_code(request, building, 1))


@router.post("/code")
async def code(
    request: Request,
    building_id: int = Query(..., ge=1),
    attempt: int = Query(1, ge=1),
    db: Session = Depends(get_db),
):
    form = await request.form()
    sid = call_sid(form)
    digits = str(form.get("Digits", ""))
    building = db.get(Building, building_id)
    if building is None:
        record_event(db, "invalid_call_state", sid, payload={"building_id": building_id})
        db.commit()
        return unavailable()
    policy = load_policy(building.policy)
    since = datetime.now(UTC) - timedelta(hours=1)
    recent_failures = (
        db.scalar(
            select(func.count(CallEvent.id)).where(
                CallEvent.building_id == building.id,
                CallEvent.event_type == "invalid_code",
                CallEvent.created_at >= since,
            )
        )
        or 0
    )
    if recent_failures >= policy.max_failed_codes_per_hour:
        record_event(db, "code_rate_limited", sid, building_id=building.id)
        db.commit()
        return unavailable("Too many invalid attempts. Please contact building staff.")

    if digits == policy.concierge_code:
        record_event(db, "concierge_requested", sid, building_id=building.id)
        db.commit()
        if not building.concierge_number:
            return unavailable("The concierge is unavailable.")
        response = VoiceResponse()
        response.dial(building.concierge_number, answer_on_bridge=True)
        return xml(response)

    unit = db.scalar(
        select(Unit).where(Unit.building_id == building.id, Unit.buzzer_code == digits)
    )
    if unit is None:
        record_event(
            db,
            "invalid_code",
            sid,
            building_id=building.id,
            payload={"attempt": attempt},
        )
        db.commit()
        if attempt >= policy.max_failed_codes:
            return unavailable("Too many invalid attempts. Goodbye.")
        return xml(prompt_for_code(request, building, attempt + 1, "Invalid code."))

    record_event(db, "unit_resolved", sid, building_id=building.id, unit_id=unit.id)
    db.commit()
    response = VoiceResponse()
    response.redirect(
        voice_url(request, "/voice/dial", building_id=building.id, unit_id=unit.id, next=1),
        method="POST",
    )
    return xml(response)


def dial_concierge_or_finish(building: Building) -> VoiceResponse:
    response = VoiceResponse()
    if building.concierge_number:
        response.say("No resident answered. Connecting you to the concierge.")
        response.dial(building.concierge_number, answer_on_bridge=True)
    else:
        response.say("Nobody is available. Goodbye.")
        response.hangup()
    return response


@router.post("/dial")
async def dial_resident(
    request: Request,
    building_id: int = Query(..., ge=1),
    unit_id: int = Query(..., ge=1),
    next: int = Query(1, ge=1),
    db: Session = Depends(get_db),
):
    form = await request.form()
    sid = call_sid(form)
    building = db.get(Building, building_id)
    unit = scoped_unit(db, building_id, unit_id)
    if building is None or unit is None:
        record_event(db, "invalid_call_state", sid, building_id=building_id, unit_id=unit_id)
        db.commit()
        return unavailable()
    policy = load_policy(building.policy)
    resident = db.scalar(
        select(Resident)
        .where(Resident.unit_id == unit.id, Resident.active.is_(True))
        .order_by(Resident.call_priority, Resident.id)
        .offset(next - 1)
        .limit(1)
    )
    if resident is None:
        record_event(db, "resident_chain_exhausted", sid, building_id=building.id, unit_id=unit.id)
        db.commit()
        return xml(dial_concierge_or_finish(building))

    record_event(
        db,
        "resident_dialed",
        sid,
        building_id=building.id,
        unit_id=unit.id,
        payload={"resident_id": resident.id, "position": next},
    )
    db.commit()
    response = VoiceResponse()
    dial = Dial(
        timeout=policy.ring_timeout,
        answer_on_bridge=True,
        action=voice_url(
            request,
            "/voice/dial-status",
            building_id=building.id,
            unit_id=unit.id,
            next=next,
        ),
        method="POST",
    )
    dial.number(
        resident.phone_number,
        url=voice_url(request, "/voice/whisper", building_id=building.id, unit_id=unit.id),
        method="POST",
    )
    response.append(dial)
    return xml(response)


@router.post("/whisper")
async def whisper(
    request: Request,
    building_id: int = Query(..., ge=1),
    unit_id: int = Query(..., ge=1),
    db: Session = Depends(get_db),
):
    form = await request.form()
    sid = call_sid(form)
    building = db.get(Building, building_id)
    unit = scoped_unit(db, building_id, unit_id)
    if building is None or unit is None:
        record_event(db, "invalid_call_state", sid, building_id=building_id, unit_id=unit_id)
        db.commit()
        return unavailable()
    policy = load_policy(building.policy)
    record_event(db, "resident_answered", sid, building_id=building.id, unit_id=unit.id)
    db.commit()
    response = VoiceResponse()
    gather = Gather(
        input="dtmf",
        num_digits=1,
        timeout=policy.gather_timeout,
        action=voice_url(request, "/voice/decision", building_id=building.id, unit_id=unit.id),
        method="POST",
    )
    gather.say(
        f"Unit {unit.label} at the front door. Press {policy.unlock_digit} to unlock, "
        f"or {policy.talk_digit} to talk."
    )
    response.append(gather)
    response.hangup()
    return xml(response)


@router.post("/decision")
async def decision(
    request: Request,
    building_id: int = Query(..., ge=1),
    unit_id: int = Query(..., ge=1),
    db: Session = Depends(get_db),
):
    form = await request.form()
    sid = call_sid(form)
    digit = str(form.get("Digits", ""))
    building = db.get(Building, building_id)
    unit = scoped_unit(db, building_id, unit_id)
    if building is None or unit is None:
        record_event(db, "invalid_call_state", sid, building_id=building_id, unit_id=unit_id)
        db.commit()
        return unavailable()
    policy = load_policy(building.policy)
    if digit == policy.talk_digit:
        record_event(db, "talk_selected", sid, building_id=building.id, unit_id=unit.id)
        db.commit()
        return xml(VoiceResponse())
    if digit != policy.unlock_digit:
        record_event(
            db,
            "invalid_decision",
            sid,
            building_id=building.id,
            unit_id=unit.id,
            payload={"digit": digit},
        )
        db.commit()
        return unavailable("Invalid selection.")

    request_id = str(uuid5(NAMESPACE_URL, f"buzzer-unlock:{sid}"))
    event = record_event(
        db,
        "unlock_published",
        sid,
        building_id=building.id,
        unit_id=unit.id,
        idempotency_key=f"unlock:{sid}",
    )
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        response = VoiceResponse()
        response.say("Door access was already requested.")
        response.hangup()
        return xml(response)

    try:
        payload = request.app.state.mqtt.publish_grant(
            building_id=building.id,
            call_sid=sid,
            unit_label=unit.label,
            grants=unit.grants,
            duration_ms=policy.unlock_duration_ms,
            request_id=request_id,
        )
    except Exception as exc:
        db.rollback()
        record_event(
            db,
            "unlock_publish_failed",
            sid,
            building_id=building.id,
            unit_id=unit.id,
            payload={"error": type(exc).__name__},
        )
        db.commit()
        return unavailable("Door access could not be requested.")
    event.payload = payload
    db.commit()
    response = VoiceResponse()
    response.say("Door open.")
    response.hangup()
    return xml(response)


@router.post("/dial-status")
async def dial_status(
    request: Request,
    building_id: int = Query(..., ge=1),
    unit_id: int = Query(..., ge=1),
    next: int = Query(1, ge=1),
    db: Session = Depends(get_db),
):
    form = await request.form()
    sid = call_sid(form)
    status = str(form.get("DialCallStatus", "unknown"))
    unit = scoped_unit(db, building_id, unit_id)
    record_event(
        db,
        "dial_completed",
        sid,
        building_id=building_id,
        unit_id=unit_id if unit else None,
        payload={"status": status, "position": next},
    )
    db.commit()
    if unit is None:
        return unavailable()
    if status in FAILED_DIAL_STATUSES:
        response = VoiceResponse()
        response.redirect(
            voice_url(
                request,
                "/voice/dial",
                building_id=building_id,
                unit_id=unit_id,
                next=next + 1,
            ),
            method="POST",
        )
        return xml(response)
    return xml(VoiceResponse())
