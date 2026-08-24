from xml.etree import ElementTree

from sqlalchemy import func, select

from app.models import Building, CallEvent


def xml_root(response):
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/xml")
    return ElementTree.fromstring(response.text)


def test_incoming_resolves_building_and_uses_its_policy(client):
    first = xml_root(client.post("/voice/incoming", data={"CallSid": "CA1", "To": "+14165550100"}))
    second = xml_root(client.post("/voice/incoming", data={"CallSid": "CA2", "To": "+14165550300"}))

    assert first.find("Gather").attrib["numDigits"] == "4"
    assert second.find("Gather").attrib["numDigits"] == "5"
    assert "building_id=1" in first.find("Gather").attrib["action"]
    assert "building_id=3" in second.find("Gather").attrib["action"]


def test_physical_buzzer_mode_forwards_directly_and_preserves_dtmf(app_bundle):
    client, session_factory, _ = app_bundle
    with session_factory() as db:
        building = db.get(Building, 1)
        building.policy = {**building.policy, "direct_forward": True}
        db.commit()

    response = client.post(
        "/voice/incoming",
        data={"CallSid": "CAphysical", "To": "+14165550100"},
    )
    root = xml_root(response)
    dial = root.find("Dial")
    number = dial.find("Number")

    assert root.find("Gather") is None
    assert dial.attrib["callerId"] == "+14165550100"
    assert dial.attrib["answerOnBridge"] == "true"
    assert number.text == "+14165550101"
    assert "url" not in number.attrib

    with session_factory() as db:
        event = db.scalar(
            select(CallEvent).where(CallEvent.event_type == "physical_buzzer_forwarded")
        )
        assert event.call_sid == "CAphysical"
        assert event.unit_id == 1


def test_unknown_twilio_number_is_rejected_and_audited(app_bundle):
    client, session_factory, _ = app_bundle
    response = client.post("/voice/incoming", data={"CallSid": "CA404", "To": "+14165559999"})

    assert "not configured" in response.text
    with session_factory() as db:
        event = db.scalar(select(CallEvent).where(CallEvent.call_sid == "CA404"))
        assert event.event_type == "unknown_destination"
        assert event.building_id is None


def test_valid_code_redirects_to_first_resident(client):
    response = client.post(
        "/voice/code?building_id=1&attempt=1", data={"CallSid": "CA3", "Digits": "0402"}
    )
    redirect = xml_root(response).find("Redirect")
    assert redirect.attrib["method"] == "POST"
    assert "unit_id=1" in redirect.text
    assert "next=1" in redirect.text


def test_concierge_code_is_policy_driven(client):
    wrong_for_second = client.post(
        "/voice/code?building_id=2&attempt=1", data={"CallSid": "CA4", "Digits": "0000"}
    )
    correct_for_second = client.post(
        "/voice/code?building_id=2&attempt=1", data={"CallSid": "CA5", "Digits": "9999"}
    )

    assert "Invalid code" in wrong_for_second.text
    children = list(xml_root(wrong_for_second))
    assert children[0].tag == "Say"
    assert children[1].tag == "Gather"
    dial = xml_root(correct_for_second).find("Dial")
    assert dial.text == "+14165550901"


def test_invalid_codes_stop_at_per_call_limit(app_bundle):
    client, session_factory, _ = app_bundle
    response = client.post(
        "/voice/code?building_id=1&attempt=3", data={"CallSid": "CA6", "Digits": "1234"}
    )

    assert "Too many invalid attempts" in response.text
    with session_factory() as db:
        count = db.scalar(
            select(func.count(CallEvent.id)).where(CallEvent.event_type == "invalid_code")
        )
        assert count == 1


def test_hourly_failure_limit_is_scoped_to_building(app_bundle):
    client, session_factory, _ = app_bundle
    with session_factory() as db:
        for index in range(30):
            db.add(
                CallEvent(
                    call_sid=f"CA-rate-{index}",
                    building_id=1,
                    event_type="invalid_code",
                    payload={},
                )
            )
        db.commit()

    limited = client.post(
        "/voice/code?building_id=1&attempt=1",
        data={"CallSid": "CAlimited", "Digits": "0402"},
    )
    unaffected = client.post(
        "/voice/code?building_id=2&attempt=1",
        data={"CallSid": "CAother", "Digits": "1103"},
    )

    assert "Too many invalid attempts" in limited.text
    assert "Redirect" in unaffected.text


def test_dial_uses_priority_and_answer_on_bridge(client):
    response = client.post("/voice/dial?building_id=1&unit_id=1&next=1", data={"CallSid": "CA7"})
    dial = xml_root(response).find("Dial")
    number = dial.find("Number")

    assert dial.attrib["answerOnBridge"] == "true"
    assert dial.attrib["timeout"] == "15"
    assert number.text == "+14165550101"
    assert "/voice/whisper?building_id=1&amp;unit_id=1" in response.text


def test_failed_dial_advances_one_based_position(client):
    response = client.post(
        "/voice/dial-status?building_id=1&unit_id=1&next=1",
        data={"CallSid": "CA8", "DialCallStatus": "no-answer"},
    )
    redirect = xml_root(response).find("Redirect")
    assert "next=2" in redirect.text

    second = client.post("/voice/dial?building_id=1&unit_id=1&next=2", data={"CallSid": "CA8"})
    assert xml_root(second).find("Dial/Number").text == "+14165550102"


def test_whisper_uses_building_specific_digits(client):
    response = client.post("/voice/whisper?building_id=2&unit_id=2", data={"ParentCallSid": "CA9"})
    gather = xml_root(response).find("Gather")
    assert "Press 5 to unlock, or 2 to talk" in gather.find("Say").text
    assert xml_root(response).find("Hangup") is not None


def test_talk_returns_empty_twiml_and_does_not_publish(app_bundle):
    client, _, mqtt = app_bundle
    response = client.post(
        "/voice/decision?building_id=1&unit_id=1",
        data={"ParentCallSid": "CA10", "Digits": "1"},
    )
    assert list(xml_root(response)) == []
    assert mqtt.published == []


def test_unlock_publishes_policy_grants_once(app_bundle):
    client, session_factory, mqtt = app_bundle
    data = {"ParentCallSid": "CA11", "CallSid": "CAchild", "Digits": "9"}

    first = client.post("/voice/decision?building_id=1&unit_id=1", data=data)
    second = client.post("/voice/decision?building_id=1&unit_id=1", data=data)

    assert "Door open" in first.text
    assert "already requested" in second.text
    assert len(mqtt.published) == 1
    grant = mqtt.published[0]
    assert grant["building_id"] == 1
    assert grant["call_sid"] == "CA11"
    assert grant["unit_label"] == "402"
    assert grant["grants"] == ["door.main", "elevator.floor.4"]
    assert grant["duration_ms"] == 5000
    with session_factory() as db:
        event = db.scalar(select(CallEvent).where(CallEvent.event_type == "unlock_published"))
        assert event.idempotency_key == "unlock:CA11"


def test_unlock_digit_does_not_leak_between_buildings(app_bundle):
    client, _, mqtt = app_bundle
    wrong = client.post(
        "/voice/decision?building_id=2&unit_id=2",
        data={"ParentCallSid": "CA12", "Digits": "9"},
    )
    right = client.post(
        "/voice/decision?building_id=2&unit_id=2",
        data={"ParentCallSid": "CA13", "Digits": "5"},
    )

    assert "Invalid selection" in wrong.text
    assert "Door open" in right.text
    assert len(mqtt.published) == 1
    assert mqtt.published[0]["duration_ms"] == 4000


def test_unit_cannot_be_used_across_buildings(client):
    response = client.post("/voice/whisper?building_id=2&unit_id=1", data={"ParentCallSid": "CA14"})
    assert "unavailable" in response.text
