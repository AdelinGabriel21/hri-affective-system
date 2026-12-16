"""Preflight: listen to the broker and say what is running.

    launcher.py check        once, after listening for 5 s; exit code 0 if a session can start
    broker_check.py --watch  for the dashboard: one JSON line per second, until Ctrl+C

--real: simulated sensor data is a fault (the real robot is used).
"""
import argparse
import json
import os
import sys
import time
from collections import deque
from dataclasses import asdict, dataclass, field
from threading import Lock

import paho.mqtt.client as mqtt

HOST = os.getenv("MQTT_HOST") or "hri.thecraceatree.com"
PORT = int(os.getenv("MQTT_PORT") or 443)
USE_WSS = (os.getenv("MQTT_USE_WSS") or "true").lower() == "true"
USERNAME = os.getenv("MQTT_USERNAME") or None
PASSWORD = os.getenv("MQTT_PASSWORD") or None

WINDOW_SECONDS = 5
CONNECT_SECONDS = 10
# Expected messages per second from the contract. Much more means two senders, much less a slow one.
RATES = {"telemetry/polar": (1, 1), "telemetry/eeg": (1, 1), "telemetry/cv": (2, 4), "affect/state": (1, 1)}
SENSORS = ("polar", "eeg", "cv")
TOPICS = ("session/state", "robot/status", *RATES)

OK, WARNING, FAULT = "ok", "warning", "fault"


@dataclass
class Line:
    name: str
    level: str
    text: str


@dataclass
class Topic:
    last: dict = field(default_factory=dict)
    recent: deque[tuple[float, dict]] = field(default_factory=deque)  # live messages of the last seconds


class Monitor:
    """Connects, keeps reconnecting, and remembers what arrived on each topic."""

    def __init__(self) -> None:
        self.topics = {name: Topic() for name in TOPICS}
        self.problem = "no answer"
        self.connected_at: float | None = None
        self.lock = Lock()
        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, transport="websockets" if USE_WSS else "tcp")
        if USE_WSS:
            self.client.ws_set_options(path="/mqtt")
            self.client.tls_set()
        if USERNAME:
            self.client.username_pw_set(USERNAME, PASSWORD)
        self.client.reconnect_delay_set(min_delay=1, max_delay=5)
        self.client.on_connect = self.on_connect
        self.client.on_disconnect = self.on_disconnect
        self.client.on_message = self.on_message
        self.client.connect_async(HOST, PORT, keepalive=15)
        self.client.loop_start()

    def on_connect(self, client, userdata, flags, reason_code, properties=None) -> None:
        if reason_code.is_failure:
            self.problem = str(reason_code)
            return
        with self.lock:  # what was seen before a lost connection says nothing about now
            self.topics = {name: Topic() for name in TOPICS}
            self.connected_at = time.monotonic()
        client.subscribe([(topic, 0) for topic in TOPICS])

    def on_disconnect(self, client, userdata, flags, reason_code, properties=None) -> None:
        self.connected_at = None
        self.problem = str(reason_code)

    def on_message(self, client, userdata, msg) -> None:
        try:
            message = json.loads(msg.payload)
        except ValueError:
            return
        if not isinstance(message, dict):
            return
        with self.lock:
            topic = self.topics[msg.topic]
            topic.last = message
            if not msg.retain:  # a retained message only proves that the sender ran at some time
                topic.recent.append((time.monotonic(), message))

    def report(self, real: bool) -> list[Line]:
        address = f"{HOST}:{PORT}"
        if self.connected_at is None:
            return [Line("broker", FAULT, f"{address} not reachable ({self.problem})")]
        with self.lock:
            now = time.monotonic()
            for topic in self.topics.values():
                while topic.recent and now - topic.recent[0][0] > WINDOW_SECONDS:
                    topic.recent.popleft()
            seconds = min(WINDOW_SECONDS, max(1.0, now - self.connected_at))
            return [
                Line("broker", OK, f"{address} connected"),
                hub_line(self.topics["affect/state"], seconds),
                session_line(self.topics["session/state"]),
                robot_line(self.topics["robot/status"]),
                *(sensor_line(sensor, self.topics[f"telemetry/{sensor}"], seconds, real) for sensor in SENSORS),
            ]


def rate_fault(name: str, count: int, seconds: float) -> str | None:
    """Two senders of the same kind have the same device name, but together they send too much."""
    return "too many messages, is it running twice?" if count > 1.6 * RATES[name][1] * seconds + 1 else None


def hub_line(affect: Topic, seconds: float) -> Line:
    count = len(affect.recent)
    if not count:
        return Line("hub", FAULT, "no affect/state: the fusion engine is not running")
    if twice := rate_fault("affect/state", count, seconds):
        return Line("hub", FAULT, f"affect/state {count / seconds:.1f}/s: {twice}")
    return Line("hub", OK, f"affect/state {count / seconds:.1f}/s")


def session_line(session: Topic) -> Line:
    data = session.last.get("data") or {}
    if not data:
        return Line("session/state", FAULT, "nothing retained: the hub has never published it")
    if "question_text" not in data:  # came with the interview flow; without it the robot never asks anything
        return Line("session/state", FAULT, "the hub is an old version without the interview: update the server")
    text = str(data.get("phase"))
    if data.get("phase") in ("baseline", "interview"):
        question = data.get("question_index")
        text += f", session {data.get('session_id')}"
        text += f", question {question + 1} of {data.get('question_count')}" if isinstance(question, int) else ""
        text += "" if data.get("adaptive") else ", non-adaptive"
    return Line("session/state", OK, text)


def robot_line(robot: Topic) -> Line:
    data = robot.last.get("data") or {}
    if not data:
        return Line("robot/status", FAULT, "never reported")
    return Line("robot/status", FAULT if data.get("state") == "offline" else OK,
                f"{data.get('state')} ({robot.last.get('device')})")


def sensor_line(sensor: str, topic: Topic, seconds: float, real: bool) -> Line:
    name = f"telemetry/{sensor}"
    messages = [message for _, message in topic.recent]
    if not messages:
        return Line(name, FAULT, "nothing arrives")
    count = len(messages)
    devices = sorted({str(m.get("device")) for m in messages})
    status = messages[-1].get("status")
    mock = any(m.get("mock") for m in messages)
    text = f"{status}, {count / seconds:.1f}/s from {' and '.join(devices)}"
    if len(devices) > 1:
        return Line(name, FAULT, f"{text}: two senders, stop one of them")
    if twice := rate_fault(name, count, seconds):
        return Line(name, FAULT, f"{text}: {twice}")
    if mock:
        return Line(name, FAULT if real else OK if status == "ok" else WARNING, f"{text}, SIMULATED (mock: true)")
    if status not in ("ok", "no_signal", "calibrating"):
        return Line(name, FAULT, text)
    if status == "ok" and seconds >= WINDOW_SECONDS and count < RATES[name][0] * seconds / 2:
        return Line(name, WARNING, f"{text}: slower than it should be")
    return Line(name, OK if status == "ok" else WARNING, text)


def check_once(monitor: Monitor, real: bool) -> int:
    print(f"Broker {HOST}:{PORT}, listening for {WINDOW_SECONDS} s ...", flush=True)
    deadline = time.monotonic() + CONNECT_SECONDS
    while monitor.connected_at is None and time.monotonic() < deadline:
        time.sleep(0.05)
    if monitor.connected_at is not None:
        time.sleep(WINDOW_SECONDS)
    lines = monitor.report(real)
    labels = {OK: "OK", WARNING: "WARN", FAULT: "FAIL"}
    for line in lines:
        print(f"  {labels[line.level]:<5} {line.name:<16} {line.text}")
    open_points = [line.name for line in lines if line.level != OK]
    print("Ready for a session." if not open_points else f"Not ready: {', '.join(open_points)}")
    return 1 if open_points else 0


def watch(monitor: Monitor, real: bool) -> None:
    time.sleep(2)  # a first report before anything could arrive would be all red
    while True:
        print(json.dumps([asdict(line) for line in monitor.report(real)]), flush=True)
        time.sleep(1)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--watch", action="store_true")
    parser.add_argument("--real", action="store_true")
    args = parser.parse_args()
    monitor = Monitor()
    try:
        if not args.watch:
            return check_once(monitor, args.real)
        watch(monitor, args.real)
    except KeyboardInterrupt:
        pass
    finally:
        monitor.client.disconnect()
        monitor.client.loop_stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
