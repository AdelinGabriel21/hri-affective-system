"""Preflight: listen to the broker for 5 s and say what is running. Start it with `launcher.py check`.

Exit code 0 if the hub, the robot and all three sensors are ready, otherwise 1.
"""
import json
import os
import sys
import time
from dataclasses import dataclass, field

import paho.mqtt.client as mqtt

HOST = os.getenv("MQTT_HOST") or "hri.thecraceatree.com"
PORT = int(os.getenv("MQTT_PORT") or 443)
USE_WSS = (os.getenv("MQTT_USE_WSS") or "true").lower() == "true"
USERNAME = os.getenv("MQTT_USERNAME") or None
PASSWORD = os.getenv("MQTT_PASSWORD") or None

LISTEN_SECONDS = 5
CONNECT_SECONDS = 10
SENSORS = ("polar", "eeg", "cv")
TOPICS = ("session/state", "robot/status", "affect/state", *(f"telemetry/{s}" for s in SENSORS))


@dataclass
class Seen:
    """Messages of one topic."""
    count: int = 0
    live: int = 0  # not retained, so the sender is running now
    last: dict = field(default_factory=dict)
    devices: set[str] = field(default_factory=set)


def listen() -> dict[str, Seen]:
    seen = {topic: Seen() for topic in TOPICS}
    refused = []

    def on_connect(client, userdata, flags, reason_code, properties=None):
        if reason_code.is_failure:
            refused.append(str(reason_code))
        else:
            client.subscribe([(topic, 0) for topic in TOPICS])

    def on_message(client, userdata, msg):
        try:
            message = json.loads(msg.payload)
        except ValueError:
            return
        if not isinstance(message, dict):
            return
        entry = seen[msg.topic]
        entry.count += 1
        entry.live += not msg.retain
        entry.last = message
        entry.devices.add(f"{message.get('device')}{' (mock)' if message.get('mock') else ''}")

    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, transport="websockets" if USE_WSS else "tcp")
    if USE_WSS:
        client.ws_set_options(path="/mqtt")
        client.tls_set()
    if USERNAME:
        client.username_pw_set(USERNAME, PASSWORD)
    client.on_connect = on_connect
    client.on_message = on_message
    print(f"Broker {HOST}:{PORT} ... ", end="", flush=True)
    try:
        client.connect(HOST, PORT, keepalive=30)
    except OSError as error:
        raise SystemExit(f"not reachable ({error})")
    client.loop_start()
    deadline = time.monotonic() + CONNECT_SECONDS
    while not client.is_connected() and not refused and time.monotonic() < deadline:
        time.sleep(0.05)
    if not client.is_connected():
        raise SystemExit(f"no connection ({refused[0] if refused else 'no answer'})")
    print(f"connected, listening for {LISTEN_SECONDS} s")
    time.sleep(LISTEN_SECONDS)
    client.disconnect()
    client.loop_stop()
    return seen


def hub_line(affect: Seen) -> tuple[bool, str]:
    if not affect.live:
        return False, "no affect/state: the fusion engine is not running"
    if len(affect.devices) > 1 or affect.live > 1.6 * LISTEN_SECONDS:
        return False, f"{affect.live} affect/state in {LISTEN_SECONDS} s: is a second fusion engine running?"
    return True, "running"


def session_line(session: Seen) -> tuple[bool, str]:
    data = session.last.get("data") or {}
    if not data:
        return False, "no session/state"
    text = str(data.get("phase"))
    if data.get("phase") not in ("idle", "finished"):
        text += f", session {data.get('session_id')}, question {data.get('question_index')}/{data.get('question_count')}"
    return True, text


def robot_line(robot: Seen) -> tuple[bool, str]:
    data = robot.last.get("data") or {}
    if not data:
        return False, "never reported"
    return data.get("state") != "offline", f"{data.get('state')} ({robot.last.get('device')})"


def sensor_line(sensor: Seen) -> tuple[bool, str]:
    if not sensor.live:
        return False, "nothing arrives"
    status = sensor.last.get("status")
    text = f"{status}, {sensor.live} messages from {', '.join(sorted(sensor.devices))}"
    if len(sensor.devices) > 1:
        return False, f"{text}: more than one sender, stop all but one"
    return status == "ok", text


def main() -> int:
    seen = listen()
    lines = [
        ("fusion hub", *hub_line(seen["affect/state"])),
        ("session/state", *session_line(seen["session/state"])),
        ("robot/status", *robot_line(seen["robot/status"])),
        *((f"telemetry/{s}", *sensor_line(seen[f"telemetry/{s}"])) for s in SENSORS),
    ]
    for name, ok, text in lines:
        print(f"  {'OK  ' if ok else 'FAIL'}  {name:<16} {text}")
    failed = [name for name, ok, _ in lines if not ok]
    print("Ready for a session." if not failed else f"Not ready: {', '.join(failed)}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
