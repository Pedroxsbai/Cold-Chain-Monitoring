import pytest

from monitoring.models import Measurement

URL = "/api/mqtt/ingest/"


@pytest.fixture
def token(settings):
    settings.COLDCHAIN = {**settings.COLDCHAIN, "MQTT_WEBHOOK_TOKEN": "tok"}
    return {"HTTP_X_MQTT_TOKEN": "tok"}


def message(key):
    return {
        "device_id": "FRIGO-A",
        "device_key": key,
        "temperature": 5.2,
        "humidity": 48,
        "sensor_ok": True,
    }


def test_forwarded_message_is_recorded(api, token, device_and_key):
    _, key = device_and_key
    assert api().post(URL, message(key), format="json", **token).status_code == 201
    assert Measurement.objects.get().temperature == 5.2


def test_wrong_device_key_is_rejected(api, token, device_and_key):
    assert api().post(URL, message("wrong"), format="json", **token).status_code == 400
    assert not Measurement.objects.exists()


def test_wrong_webhook_token_is_rejected(api, token, device_and_key):
    _, key = device_and_key
    response = api().post(URL, message(key), format="json", HTTP_X_MQTT_TOKEN="no")
    assert response.status_code == 403
