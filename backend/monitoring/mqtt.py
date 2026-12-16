"""Readings published by nodes over MQTT.

The message is the HTTP payload plus the node's key (`device_key`): MQTT has no
`X-Device-Key` header. Used by the broker webhook and by `manage.py mqtt_subscriber`.
"""

from collections.abc import Mapping

from audit.models import EventLog
from audit.services import log_event

from .models import Device
from .serializers import MeasurementIngestSerializer
from .services import record_measurement


class MqttRejected(Exception):
    """A message that cannot become a measurement."""


def ingest_mqtt_message(data):
    if not isinstance(data, Mapping):
        raise MqttRejected("Le message doit être un objet JSON.")
    device_id = str(data.get("device_id") or "")
    device = Device.objects.select_related("fridge").filter(device_id=device_id).first()
    if device is None or not device.check_api_key(str(data.get("device_key") or "")):
        log_event(EventLog.Type.DEVICE_KEY_REJECTED, actor_label=device_id[:150] or "?", via="mqtt")
        raise MqttRejected("Clé de nœud invalide.")
    serializer = MeasurementIngestSerializer(data=data)
    if not serializer.is_valid():
        raise MqttRejected(f"Message invalide : {serializer.errors}")
    if device.fridge is None:
        raise MqttRejected("Ce nœud n'est rattaché à aucun frigo.")
    reading = serializer.validated_data
    return record_measurement(
        device,
        temperature=reading.get("temperature"),
        humidity=reading.get("humidity"),
        sensor_ok=reading["sensor_ok"],
        firmware=reading.get("firmware", ""),
    )
