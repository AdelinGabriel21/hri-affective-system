"""Session recorder (story B4): stores every message on the contract topics in SQLite.

    python recorder.py

Setup on the server: README.md. Check a recording: python summarize.py <session_id>
"""
import os
import time
import uuid

import paho.mqtt.client as mqtt

from store import DB_PATH, SessionStore, open_db  # loads .env

BROKER_HOST = os.getenv("MQTT_HOST", "localhost")
BROKER_PORT = int(os.getenv("MQTT_PORT", 1883))
USE_WSS = os.getenv("MQTT_USE_WSS", "false").lower() == "true"
MQTT_USERNAME = os.getenv("MQTT_USERNAME") or None
MQTT_PASSWORD = os.getenv("MQTT_PASSWORD") or None

TOPICS = [("session/#", 1), ("robot/#", 1), ("telemetry/#", 0), ("affect/#", 0)]


def create_client(store: SessionStore) -> mqtt.Client:
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"recorder-{uuid.uuid4().hex[:8]}",
                         transport="websockets" if USE_WSS else "tcp")
    if USE_WSS:
        client.tls_set()
    if MQTT_USERNAME:
        client.username_pw_set(MQTT_USERNAME, MQTT_PASSWORD)

    def on_connect(client, userdata, flags, reason_code, properties=None):
        print(f"[RECORDER] Connected ({reason_code})")
        client.subscribe(TOPICS)

    def on_disconnect(client, userdata, flags, reason_code, properties=None):
        print(f"[RECORDER] Connection lost ({reason_code}), reconnecting...")

    def on_message(client, userdata, msg):
        store.record(msg.topic, msg.payload.decode(errors="replace"), bool(msg.retain), time.time())

    client.on_connect = on_connect
    client.on_disconnect = on_disconnect
    client.on_message = on_message
    client.reconnect_delay_set(min_delay=1, max_delay=10)
    return client


def main() -> None:
    conn = open_db()
    client = create_client(SessionStore(conn))
    print(f"[RECORDER] {BROKER_HOST}:{BROKER_PORT} -> {DB_PATH}")
    client.connect_async(BROKER_HOST, BROKER_PORT, keepalive=30)
    try:
        client.loop_forever(retry_first_connection=True)  # also survives a broker that starts later
    except KeyboardInterrupt:
        print("[RECORDER] Stopped.")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
