"""Plays the robot, so interview sessions can be tested without NAO or Choregraphe.

    python fake_robot.py                 every command takes 3 s
    python fake_robot.py --seconds 6

Behaves like robot-nao/nao_mqtt_bridge.py towards the hub: prints every robot/command, reports
"speaking" and then "idle", can be interrupted by "stop", falls silent when the session is finished
and reports "offline" when it quits. Do not run it while the real bridge is connected.

Broker settings come from .env (see .env.example); the default is the public broker.
"""
import argparse
import json
import os
import queue
import threading
import time

import paho.mqtt.client as mqtt
from dotenv import load_dotenv

load_dotenv()

MQTT_HOST = os.getenv("MQTT_HOST", "hri.thecraceatree.com")
MQTT_PORT = int(os.getenv("MQTT_PORT", 443))
USE_WSS = os.getenv("MQTT_USE_WSS", "true").lower() == "true"
MQTT_USERNAME = os.getenv("MQTT_USERNAME") or None
MQTT_PASSWORD = os.getenv("MQTT_PASSWORD") or None


def status_message(state: str, last_command_id: str | None) -> str:
    return json.dumps({
        "v": 1, "source": "robot", "device": "fake_robot", "timestamp": time.time(), "status": "ok", "mock": True,
        "data": {"state": state, "last_command_id": last_command_id, "robot": "fake_robot"},
    })


class FakeRobot:
    def __init__(self, client: mqtt.Client, seconds: float):
        self.client = client
        self.seconds = seconds
        self.last_command_id: str | None = None
        self.commands: queue.Queue[dict] = queue.Queue()
        self.interrupt = threading.Event()
        self.started = time.time()

    def log(self, text: str) -> None:
        print(f"[ROBOT {time.time() - self.started:6.1f}s] {text}", flush=True)

    def publish(self, state: str) -> None:
        self.client.publish("robot/status", status_message(state, self.last_command_id), qos=1, retain=True)

    def on_connect(self, client, userdata, flags, reason_code, properties=None) -> None:
        self.log(f"connected ({reason_code})")
        client.subscribe([("robot/command", 1), ("session/state", 1)])
        self.publish("idle")

    def on_message(self, client, userdata, msg) -> None:
        data = json.loads(msg.payload).get("data") or {}
        if msg.topic == "robot/command" and data.get("action") != "stop":
            self.commands.put(data)
        elif msg.topic == "robot/command" or data.get("phase") == "finished":
            self.log("stop" if msg.topic == "robot/command" else "session finished")
            self.interrupt.set()

    def run(self) -> None:
        while True:
            try:
                command = self.commands.get(timeout=0.5)  # the timeout keeps Ctrl+C working on Windows
            except queue.Empty:
                continue
            self.interrupt.clear()
            self.last_command_id = command.get("command_id")
            self.log(f"{self.last_command_id} {command.get('intent', '')} [{command.get('animation')}] "
                     f"\"{command.get('text')}\"")
            self.publish("speaking")
            if self.interrupt.wait(self.seconds):
                self.log(f"{self.last_command_id} CUT OFF")
            self.publish("idle")


def main() -> None:
    parser = argparse.ArgumentParser(description="Play the robot on the broker (contract v1).")
    parser.add_argument("--seconds", type=float, default=3.0, help="how long every command takes (default: 3)")
    args = parser.parse_args()

    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, transport="websockets" if USE_WSS else "tcp")
    if USE_WSS:
        client.tls_set()
    if MQTT_USERNAME:
        client.username_pw_set(MQTT_USERNAME, MQTT_PASSWORD)
    robot = FakeRobot(client, args.seconds)
    client.will_set("robot/status", status_message("offline", None), qos=1, retain=True)
    client.on_connect = robot.on_connect
    client.on_message = robot.on_message
    client.connect(MQTT_HOST, MQTT_PORT, 30)
    client.loop_start()
    try:
        robot.run()
    except KeyboardInterrupt:
        client.publish("robot/status", status_message("offline", robot.last_command_id), qos=1, retain=True).wait_for_publish(2)
    finally:
        client.loop_stop()
        client.disconnect()


if __name__ == "__main__":
    main()
