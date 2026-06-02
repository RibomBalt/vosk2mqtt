import threading
from .utils import get_logger
from .config import APP_CONFIG
from .model import MQTTActionConfig
import paho.mqtt.client as mqtt
from contextlib import contextmanager

logger = get_logger(__name__)


@contextmanager
def mqtt_client():
    mqtt_config = APP_CONFIG.mqtt
    client = mqtt.Client()
    if mqtt_config.username and mqtt_config.password:
        client.username_pw_set(mqtt_config.username, mqtt_config.password)
    client.connect(mqtt_config.host, mqtt_config.port, 60)
    try:
        yield client
    finally:
        client.disconnect()


class MQTTPublishThread(threading.Thread):
    def __init__(self, action_config: MQTTActionConfig):
        super().__init__()
        self.action_config = action_config

    def run(self):
        with mqtt_client() as client:
            client.publish(self.action_config.topic, self.action_config.payload)


def debug_push_mic_db(db: float):
    config = MQTTActionConfig(topic="ha/debug/mic-db", payload=f"{db:.2f}")
    MQTTPublishThread(config).start()
