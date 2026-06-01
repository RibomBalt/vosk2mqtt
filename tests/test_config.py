from kws.config import APP_CONFIG
import os


def test_config():
    username = os.getenv("MQTT_USERNAME", None)
    assert APP_CONFIG.mqtt.username == username, (
        f"Expected MQTT username '{username}', but got '{APP_CONFIG.mqtt.username}'"
    )

    password = os.getenv("MQTT_PASSWORD", None)
    assert APP_CONFIG.mqtt.password == password, (
        f"Expected MQTT password '{password}', but got '{APP_CONFIG.mqtt.password}'"
    )
