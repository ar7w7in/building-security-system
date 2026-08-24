import json
import logging
from datetime import UTC, datetime
from uuid import uuid4

import paho.mqtt.client as mqtt

from app.config import get_settings

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger("mqtt-simulator")


def main() -> None:
    settings = get_settings()
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"relay-simulator-{uuid4()}")
    if settings.mqtt_username:
        client.username_pw_set(settings.mqtt_username, settings.mqtt_password)

    def on_connect(client, userdata, flags, reason_code, properties):
        if reason_code != 0:
            raise RuntimeError(f"MQTT connection failed: {reason_code}")
        client.subscribe("building/+/access/request", qos=1)
        logger.info("Simulator listening for access requests")

    def on_message(client, userdata, message):
        data = json.loads(message.payload.decode("utf-8"))
        building_id = message.topic.split("/")[1]
        expires_at = datetime.fromisoformat(data["expires_at"].replace("Z", "+00:00"))
        accepted = expires_at >= datetime.now(UTC) and data["duration_ms"] <= 30000
        logger.info(
            "building=%s unit=%s grants=%s duration_ms=%s accepted=%s",
            building_id,
            data.get("unit"),
            data.get("grants"),
            data.get("duration_ms"),
            accepted,
        )
        ack = {
            "request_id": data.get("request_id"),
            "call_sid": data.get("call_sid"),
            "accepted": accepted,
            "processed_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        }
        client.publish(
            f"building/{building_id}/access/status",
            json.dumps(ack, separators=(",", ":")),
            qos=1,
            retain=False,
        )

    client.on_connect = on_connect
    client.on_message = on_message
    client.connect(settings.mqtt_host, settings.mqtt_port)
    client.loop_forever()


if __name__ == "__main__":
    main()
