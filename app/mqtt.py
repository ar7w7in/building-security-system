from __future__ import annotations

import json
import logging
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import paho.mqtt.client as mqtt
from sqlalchemy.orm import Session

from app.audit import record_event
from app.config import Settings

logger = logging.getLogger(__name__)


class MQTTService:
    def __init__(self, settings: Settings, session_factory: Callable[[], Session]):
        self.settings = settings
        self.session_factory = session_factory
        self.client = mqtt.Client(
            mqtt.CallbackAPIVersion.VERSION2, client_id=f"buzzer-api-{uuid4()}"
        )
        if settings.mqtt_username:
            self.client.username_pw_set(settings.mqtt_username, settings.mqtt_password)
        self.client.on_connect = self._on_connect
        self.client.on_message = self._on_message
        self.started = False

    def start(self) -> None:
        if not self.settings.mqtt_enabled or self.started:
            return
        self.client.connect_async(self.settings.mqtt_host, self.settings.mqtt_port)
        self.client.loop_start()
        self.started = True

    def stop(self) -> None:
        if self.started:
            self.client.disconnect()
            self.client.loop_stop()
            self.started = False

    def publish_grant(
        self,
        *,
        building_id: int,
        call_sid: str,
        unit_label: str,
        grants: list[str],
        duration_ms: int,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        now = datetime.now(UTC)
        payload = {
            "request_id": request_id or str(uuid4()),
            "call_sid": call_sid,
            "unit": unit_label,
            "grants": grants,
            "duration_ms": duration_ms,
            "expires_at": (now + timedelta(milliseconds=duration_ms))
            .isoformat()
            .replace("+00:00", "Z"),
        }
        if not self.settings.mqtt_enabled:
            logger.info("MQTT disabled; grant not published: %s", payload)
            return payload
        info = self.client.publish(
            f"building/{building_id}/access/request",
            json.dumps(payload, separators=(",", ":")),
            qos=1,
            retain=False,
        )
        if info.rc != mqtt.MQTT_ERR_SUCCESS:
            raise RuntimeError(f"MQTT publish failed with code {info.rc}")
        return payload

    def _on_connect(self, client, userdata, flags, reason_code, properties):
        if reason_code == 0:
            client.subscribe("building/+/access/status", qos=1)
        else:
            logger.error("MQTT connection failed: %s", reason_code)

    def _on_message(self, client, userdata, message):
        try:
            data = json.loads(message.payload.decode("utf-8"))
            building_id = int(message.topic.split("/")[1])
            with self.session_factory() as db:
                record_event(
                    db,
                    "unlock_acknowledged",
                    data.get("call_sid"),
                    building_id=building_id,
                    payload=data,
                    idempotency_key=(
                        f"ack:{data['request_id']}" if data.get("request_id") else None
                    ),
                )
                db.commit()
        except Exception:
            logger.exception("Could not process MQTT acknowledgement on %s", message.topic)
