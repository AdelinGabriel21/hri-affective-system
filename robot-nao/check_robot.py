"""Check the robot before a session: speech, every animation tag, stop, and what the bridge reports meanwhile.

    run.bat check        (Windows)        bash run.sh check        (WSL/Linux)

Uses the bridge's own code, so what works here works in a session. Nothing is sent to the broker. Stop the
bridge first: two programs would control the robot. Exit code 0 if everything worked, 1 if something failed.
"""
import json
import sys
import threading
import time
from typing import Callable

import nao_mqtt_bridge
from nao_mqtt_bridge import ANIMATION_TAGS, NAO_IP, NAO_PORT, NaoBridge

TEST_SENTENCE = "Hello! This is a test. I am ready for the interview."
LONG_SENTENCE = "This sentence is long on purpose, because I should be interrupted before I get to the end of it, " \
                "and if you can hear these last words, then the stop command does not work."
STEP_TIMEOUT_SEC = 30.0   # NAOqi calls can hang instead of failing
STOP_LIMIT_SEC = 3.0      # silent this soon after "stop"
MIN_MOVEMENT_RAD = 0.05   # about 3 degrees; less means that the animation did not play


class StatusLog:
    """Stands in for the MQTT client and remembers what the bridge would have published."""

    def __init__(self) -> None:
        self.states: list[tuple[str, str | None]] = []

    def publish(self, topic: str, payload: str, qos: int = 0, retain: bool = False) -> None:
        data = json.loads(payload)["data"]
        self.states.append((data["state"], data["last_command_id"]))


def command(command_id: str, action: str, text: str | None = None, animation: str | None = None) -> dict:
    return {"v": 1, "source": "hub", "device": "check_robot", "timestamp": time.time(), "status": "ok", "mock": False,
            "data": {"command_id": command_id, "action": action, "text": text, "animation": animation,
                     "speech_rate": 1.0}}


def with_timeout(step: Callable[[], None]) -> str | None:
    """Run a step; returns what went wrong, or None."""
    problem: list[str | None] = [f"no answer from the robot for {STEP_TIMEOUT_SEC:.0f} s"]

    def run() -> None:
        try:
            step()
            problem[0] = None
        except Exception as error:
            problem[0] = str(error) or type(error).__name__

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    thread.join(STEP_TIMEOUT_SEC)
    return problem[0]


def check_speech(bridge: NaoBridge, log: StatusLog) -> None:
    """One sentence; the hub needs speaking and then idle, both with the id of the command."""
    log.states.clear()
    bridge.handle_command(command("check-say", "say", TEST_SENTENCE))
    expected = [("speaking", "check-say"), ("idle", "check-say")]
    if log.states != expected:
        raise RuntimeError(f"robot/status was {log.states}, expected {expected}")


def check_animation(bridge: NaoBridge, tag: str) -> None:
    """Play one tag and measure whether any joint really moved."""
    start = bridge.motion.getAngles("Body", True)
    errors: list[Exception] = []

    def play() -> None:
        try:
            bridge.execute_animation(tag)
        except Exception as error:
            errors.append(error)

    bridge.abort_flag.clear()
    player = threading.Thread(target=play, daemon=True)
    player.start()
    movement = 0.0
    while player.is_alive():
        angles = bridge.motion.getAngles("Body", True)
        movement = max(movement, *(abs(a - b) for a, b in zip(angles, start)))
        time.sleep(0.05)
    if errors:
        raise errors[0]
    if tag == "idle":  # already standing, so it need not move
        family = bridge.posture.getPostureFamily()
        if family != "Standing":
            raise RuntimeError(f"the robot is not standing but {family}")
    elif movement < MIN_MOVEMENT_RAD:
        raise RuntimeError("no joint moved")


def check_stop(bridge: NaoBridge, log: StatusLog) -> None:
    """Interrupt a long sentence, like "Stop the session" in the app."""
    speaker = threading.Thread(target=bridge.handle_command, daemon=True,
                               args=(command("check-long", "say", LONG_SENTENCE),))
    speaker.start()
    time.sleep(2)
    if not speaker.is_alive():
        raise RuntimeError("the long sentence ended before it could be stopped")
    log.states.clear()
    stopper = threading.Thread(target=bridge.handle_command, args=(command("check-stop", "stop"),), daemon=True)
    stopper.start()
    speaker.join(STOP_LIMIT_SEC)
    if speaker.is_alive():
        raise RuntimeError(f"still speaking {STOP_LIMIT_SEC:.0f} s after stop")
    stopper.join()
    if log.states != [("idle", "check-stop")]:
        raise RuntimeError(f"robot/status was {log.states}, expected idle with the id of the stop command")


def print_robot_info(bridge: NaoBridge) -> None:
    """Things that work in NAOqi but still spoil a session. Each is skipped if the robot does not have it."""
    def service_value(service: str, method: str) -> object:
        try:
            return getattr(bridge.session.service(service), method)()
        except Exception:
            return None

    language = service_value("ALTextToSpeech", "getLanguage")
    battery = service_value("ALBattery", "getBatteryCharge")
    volume = service_value("ALAudioDevice", "getOutputVolume")
    life = service_value("ALAutonomousLife", "getState")
    print(f"[INFO] language: {language}, volume: {volume}, battery: {battery} %, Autonomous Life: {life}")
    if language not in (None, "English"):
        print("[WARNING] The interview is in English: change the robot's language.")
    if battery is not None and battery < 40:
        print("[WARNING] Low battery: keep it on the charger until the session.")
    if life not in (None, "disabled"):
        print("[WARNING] Autonomous Life is on: the robot may move and talk by itself. Switch it off.")


def main() -> int:
    log = StatusLog()
    bridge = NaoBridge(NAO_IP, NAO_PORT, log)  # wakes the robot up and lets it stand; exits if it can't connect
    with_timeout(lambda: print_robot_info(bridge))

    steps: list[tuple[str, Callable[[], None]]] = [("speech", lambda: check_speech(bridge, log))]
    steps += [(f"animation {tag}", lambda tag=tag: check_animation(bridge, tag)) for tag in ANIMATION_TAGS]
    steps += [("stop", lambda: check_stop(bridge, log))]

    failed = {}
    try:
        for name, step in steps:
            print(f"[CHECK] {name} ...")
            problem = with_timeout(step)
            print(f"[{'FAILED' if problem else 'OK'}] {name}{f': {problem}' if problem else ''}")
            if problem:
                failed[name] = problem
    finally:
        with_timeout(bridge.shutdown)  # sits down and releases the motors, also after Ctrl+C

    print("=" * 60)
    if not failed:
        print(f"[RESULT] Everything works on {nao_mqtt_bridge.ROBOT_NAME}: speech, {', '.join(ANIMATION_TAGS)}, stop.")
        return 0
    print(f"[RESULT] Failed on {nao_mqtt_bridge.ROBOT_NAME}:")
    for name, problem in failed.items():
        print(f"  - {name}: {problem}")
    return 1


if __name__ == "__main__":
    try:
        code = main()
    except KeyboardInterrupt:
        code = 130
    sys.stdout.flush()
    nao_mqtt_bridge.os._exit(code)  # a hanging NAOqi call must not keep the program alive
