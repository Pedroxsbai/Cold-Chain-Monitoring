import json
import logging
import ssl

import paho.mqtt.client as mqtt
from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import close_old_connections

from monitoring.mqtt import MqttRejected, ingest_mqtt_message

logger = logging.getLogger("incidents")


class Command(BaseCommand):
    help = "Écoute le broker MQTT et enregistre les mesures (PC local ou serveur permanent)."

    def handle(self, *args, **options):
        config = settings.COLDCHAIN
        client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
        if config["MQTT_USERNAME"]:
            client.username_pw_set(config["MQTT_USERNAME"], config["MQTT_PASSWORD"])
        if config["MQTT_TLS"]:
            client.tls_set(cert_reqs=ssl.CERT_REQUIRED)
        client.on_connect = self.on_connect
        client.on_message = self.on_message
        self.stdout.write(f"Connexion à {config['MQTT_HOST']}:{config['MQTT_PORT']}…")
        client.connect(config["MQTT_HOST"], config["MQTT_PORT"])
        try:
            client.loop_forever()
        except KeyboardInterrupt:
            client.disconnect()

    def on_connect(self, client, userdata, flags, reason_code, properties):
        if reason_code.is_failure:
            self.stderr.write(f"Connexion refusée : {reason_code}")
            return
        # Subscribing here also restores the subscription after a reconnection.
        client.subscribe(settings.COLDCHAIN["MQTT_TOPIC"], qos=1)
        self.stdout.write(f"Abonné à {settings.COLDCHAIN['MQTT_TOPIC']}")

    def on_message(self, client, userdata, message):
        close_old_connections()
        try:
            ingest_mqtt_message(json.loads(message.payload))
        except (MqttRejected, ValueError) as error:
            logger.warning("Message MQTT rejeté (%s) : %s", message.topic, error)
        except Exception:
            logger.exception("Échec du traitement d'un message MQTT (%s)", message.topic)
