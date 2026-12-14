"""Live monitor: one readable line per second with the sensors and every fusion method.

    python live_monitor.py

Uses the same MQTT_HOST / MQTT_PORT / MQTT_USE_WSS settings as the engine. Only reads from the
broker, so it can run next to everything else. Example line:

  22:15:03 interview | CV sad 0.96 v-0.72 a-0.40 | HR  81 RMSSD 31 | FAA -0.05 calm 0.41 | weighted 0.62 stressed | fuzzy 0.48 unsure | *kalman 0.55 stressed

The * marks the method that drives the robot. Robot commands are printed as they happen.
"""
import json
import os
import time
import uuid

import paho.mqtt.client as mqtt
from dotenv import load_dotenv

load_dotenv()

BROKER_HOST = os.getenv("MQTT_HOST", "localhost")
BROKER_PORT = int(os.getenv("MQTT_PORT", 1883))
USE_WSS = os.getenv("MQTT_USE_WSS", "false").lower() == "true" or BROKER_PORT == 443

latest = {"cv": None, "polar": None, "eeg": None}
status = {"cv": "missing", "polar": "missing", "eeg": "missing"}


def fmt(x, spec):
    return "  –  " if x is None else format(x, spec)


def sensor_part(source):
    d = latest[source]
    if status[source] != "ok" or not d:
        return f"{source.upper()} {status[source]}"
    if source == "cv":
        return (f"CV {str(d.get('emotion', '?'))[:8]:8s} {fmt(d.get('emotion_confidence'), '.2f')} "
                f"v{fmt(d.get('valence'), '+.2f')} a{fmt(d.get('arousal'), '+.2f')}")
    if source == "polar":
        return f"HR {fmt(d.get('hr_bpm'), '3.0f')} RMSSD {fmt(d.get('rmssd_ms'), '3.0f')}"
    return f"FAA {fmt(d.get('faa'), '+.2f')} calm {fmt(d.get('calm_score'), '.2f')}"


def on_connect(client, userdata, flags, reason_code, properties=None):
    print(f"[MONITOR] Connected to {BROKER_HOST}:{BROKER_PORT}. Waiting for the engine (1 line per second)...")
    client.subscribe([("telemetry/#", 0), ("affect/compare", 0), ("robot/command", 1)])


def on_message(client, userdata, msg):
    try:
        packet = json.loads(msg.payload.decode())
    except (UnicodeDecodeError, json.JSONDecodeError):
        return
    if not isinstance(packet, dict) or packet.get("v") != 1:
        return
    data = packet.get("data")

    if msg.topic.startswith("telemetry/"):
        source = msg.topic.split("/", 1)[1]
        if source in latest:
            status[source] = packet.get("status", "?")
            latest[source] = data
        return

    if msg.topic == "robot/command" and data:
        print(f"   >>> ROBOT {data.get('intent') or data.get('action')} ({data.get('fusion_method')}): "
              f"{data.get('text')!r}")
        return

    if msg.topic == "affect/compare" and data:
        methods = data.get("methods", {})
        driver = data.get("driver")
        fused = " | ".join(
            f"{'*' if name == driver else ''}{name} {r.get('stress', 0):.2f} {r.get('mood', '?')}"
            for name, r in methods.items()
        )
        sensors = " | ".join(sensor_part(s) for s in ("cv", "polar", "eeg"))
        print(f"{time.strftime('%H:%M:%S')} {str(data.get('phase')):9s} | {sensors} | {fused}")


def main():
    client_id = f"live-monitor-{uuid.uuid4().hex[:6]}"
    if USE_WSS:
        client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=client_id, transport="websockets")
        client.tls_set()
    else:
        client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=client_id)
    client.on_connect = on_connect
    client.on_message = on_message
    client.connect(BROKER_HOST, BROKER_PORT, 60)
    try:
        client.loop_forever()
    except KeyboardInterrupt:
        print("[MONITOR] Stopped.")


if __name__ == "__main__":
    main()
