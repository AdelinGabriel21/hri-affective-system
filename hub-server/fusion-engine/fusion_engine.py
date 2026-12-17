"""Multimodal fusion engine with A/B comparison of fusion strategies (contract v1).

Every tick (1 Hz) the same baseline-normalized sensor channels go to every strategy in
fusion_strategies.py (weighted / fuzzy / kalman):

  * the *driver* publishes affect/state and decides when the robot reacts;
  * the others run in shadow mode: same input, their output goes to affect/compare and to the
    comparison files, and they record the interventions they *would* have triggered.

FUSION_DRIVER=weighted|fuzzy|kalman fixes the driver. FUSION_DRIVER=ab assigns one of AB_METHODS
to each session, always the one that has driven the fewest sessions so far, so the robot's
reactions can be compared between sessions (A/B test). Everything is stored per run in
COMPARISON_DIR/<run_id>/, see comparison_logger.py; compare_sessions.py builds the overview.

A session also runs the interview (interview.py): after the baseline the robot says the intro and
asks the first question, next_question moves on, and the closing line ends the session.

Subscribes: telemetry/#, robot/status, session/control
Publishes:  affect/state, affect/compare, affect/intervention_eval, robot/command, session/state
"""
import json
import math
import os
import random
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path

import paho.mqtt.client as mqtt
from dotenv import load_dotenv

from comparison_logger import ComparisonLogger, completed_runs_by_driver
from fusion_strategies import (
    STRATEGIES, KalmanFusion, PolicyGate, Reading, classify_circumplex, clamp, stress_index,
)
from interview import InterviewFlow, Line, RobotLink, Script, load_script

load_dotenv()

BROKER_HOST = os.getenv("MQTT_HOST", "localhost")
BROKER_PORT = int(os.getenv("MQTT_PORT", 1883))
# Port 443 is the public Cloudflare endpoint, which only speaks WebSockets over TLS
USE_WSS = os.getenv("MQTT_USE_WSS", "false").lower() == "true" or BROKER_PORT == 443
MQTT_USERNAME = os.getenv("MQTT_USERNAME") or None
MQTT_PASSWORD = os.getenv("MQTT_PASSWORD") or None

CONTRACT_VERSION = 1
SOURCES = ("polar", "eeg", "cv")

TICK_SECONDS = 1.0
STALE_SECONDS = 3.0
BASELINE_SECONDS = float(os.getenv("BASELINE_SECONDS", 60))
INTERVENTION_COOLDOWN_SEC = 30.0   # at most one adaptive intervention in this time
INTERVENTION_STRESS = float(os.getenv("INTERVENTION_STRESS", 0.4))  # the robot steps in from this stress (0..1) on...
INTERVENTION_TICKS = 5             # ...when it lasts this many seconds
POST_INTERVENTION_DELAY_SEC = 12.0
FAA_SCALE = 0.2               # fallback for FAA before the baseline exists

FUSION_DRIVER = os.getenv("FUSION_DRIVER", "ab").strip().lower()
AB_METHODS = [m.strip().lower() for m in os.getenv("AB_METHODS", "fuzzy,kalman").split(",") if m.strip()]
COMPARISON_DIR = Path(os.getenv("COMPARISON_DIR") or Path(__file__).resolve().parent / "comparisons")
KALMAN_Q = float(os.getenv("KALMAN_Q", 0.02))
KALMAN_TAU = float(os.getenv("KALMAN_TAU", 30))

clock = time.time  # swapped for a fake clock when replaying in tests

# Adaptive policy: mood -> (intent, text, animation tag known by the NAO bridge, speech rate).
# The robot stays quiet in every other mood: it only helps with stress, it does not comment on good answers.
POLICY = {
    "stressed": ("SOOTHE", "Take your time. Let's take a deep breath before we continue.", "open_arms", 0.85),
    "unsure":   ("ENCOURAGE", "You are doing fine. There is no rush, take a moment to think.", "nod", 0.95),
}
# Interview lines: animation tag per kind, spoken at normal speed
LINE_ANIMATION = {"intro": "open_arms", "question": "explain", "closing": "nod"}
CONTRACT_LABEL = {"stressed": "stressed", "calm_confident": "calm"}  # everything else -> neutral


def make_strategies():
    strategies = {name: cls() for name, cls in STRATEGIES.items()}
    strategies["kalman"] = KalmanFusion(q=KALMAN_Q, tau=KALMAN_TAU)
    return strategies


# --------------------------------------------------------------------------- baseline

FEATURES = {"polar": ("hr_bpm", "rmssd_ms"), "eeg": ("faa", "calm_score"), "cv": ("valence", "arousal")}
MIN_STD = {"hr_bpm": 3.0, "rmssd_ms": 5.0, "faa": 0.02, "calm_score": 0.05}


class Baseline:
    """Resting statistics per feature, collected for BASELINE_SECONDS from the first sample."""

    def __init__(self):
        self.started_at = None
        self.samples = {}
        self.history = []   # (source, data) of every baseline message, to estimate sensor noise
        self.stats = None   # {(source, feature): (mean, std)} once frozen

    @property
    def ready(self):
        return self.stats is not None

    def add(self, source, data, now):
        if self.ready or not data:
            return
        if self.started_at is None:
            self.started_at = now
        self.history.append((source, data))
        for feature in FEATURES.get(source, ()):
            value = data.get(feature)
            if isinstance(value, (int, float)):
                self.samples.setdefault((source, feature), []).append(float(value))

    def update(self, now):
        """Freeze the statistics once the window is over. Returns True on the tick it freezes."""
        if self.ready or self.started_at is None or now - self.started_at < BASELINE_SECONDS:
            return False
        self.stats = {}
        for key, xs in self.samples.items():
            if len(xs) < 5:
                continue
            mean = sum(xs) / len(xs)
            std = math.sqrt(sum((x - mean) ** 2 for x in xs) / len(xs))
            self.stats[key] = (mean, max(std, MIN_STD.get(key[1], 0.05)))
        return True

    def z(self, source, feature, value):
        if value is None or not self.stats or (source, feature) not in self.stats:
            return None
        mean, std = self.stats[(source, feature)]
        return (value - mean) / std

    def mean(self, source, feature):
        if not self.stats or (source, feature) not in self.stats:
            return None
        return self.stats[(source, feature)][0]


def squash(z):
    """Unbounded z-score to -1..1 (z = +-2 gives about +-0.76)."""
    return math.tanh(z / 2.0)


def to_channels(source, data, baseline):
    """One sensor message -> normalized fusion channels (see fusion_strategies.py)."""
    out = {}
    if source == "polar":
        parts = []
        z_hr = baseline.z("polar", "hr_bpm", data.get("hr_bpm"))
        if z_hr is not None:
            parts.append(z_hr)
        z_rmssd = baseline.z("polar", "rmssd_ms", data.get("rmssd_ms"))
        if z_rmssd is not None:
            parts.append(-z_rmssd)  # lower HRV than at rest = more aroused
        if parts:
            out["polar_a"] = squash(sum(parts) / len(parts))
    elif source == "eeg":
        faa = data.get("faa")
        if faa is not None:
            z_faa = baseline.z("eeg", "faa", faa)
            out["eeg_v"] = squash(z_faa) if z_faa is not None else math.tanh(faa / FAA_SCALE)
        z_calm = baseline.z("eeg", "calm_score", data.get("calm_score"))
        if z_calm is not None:
            out["eeg_a"] = squash(-z_calm)
    elif source == "cv":
        # Already a calibrated circumplex estimate: only remove the person's resting-face offset
        for feature, channel in (("valence", "cv_v"), ("arousal", "cv_a")):
            value = data.get(feature)
            if value is not None:
                out[channel] = clamp(value - (baseline.mean("cv", feature) or 0.0))
    return out


def estimate_channel_noise(baseline):
    """Measurement noise per channel at rest: half the mean squared tick-to-tick change.

    Affect barely changes while resting, so fast fluctuations are mostly sensor noise. The
    Kalman filter uses these values to trust quiet sensors more than noisy ones.
    """
    series = {}
    for source, data in baseline.history:
        for channel, value in to_channels(source, data, baseline).items():
            series.setdefault(channel, []).append(value)
    noise = {}
    for channel, xs in series.items():
        if len(xs) >= 5:
            diffs = [b - a for a, b in zip(xs, xs[1:])]
            noise[channel] = round(sum(d * d for d in diffs) / len(diffs) / 2.0, 5)
    return noise


def sensor_confidence(source, data):
    if source == "cv":
        return clamp(float(data.get("emotion_confidence") or 0.9), 0.0, 1.0)
    if source == "polar":
        confidence = 0.95 if data.get("contact") is not False else 0.3
        return confidence if data.get("rmssd_ms") is not None else confidence * 0.8
    return 0.85  # eeg: the Crown reports no per-sample quality yet


# --------------------------------------------------------------------------- runs

class Run:
    """One session (started by the app) or one demo run (engine started without a session)."""

    def __init__(self, kind, driver, interview_type=None, adaptive=True, script: Script | None = None):
        stamp = f"{datetime.now():%Y-%m-%dT%H-%M-%S}_{uuid.uuid4().hex[:4]}"
        self.run_id = stamp if kind == "session" else f"demo_{stamp}"
        self.kind = kind
        self.driver = driver
        self.interview_type = interview_type
        self.adaptive = adaptive
        self.phase = "baseline"
        self.flow = InterviewFlow(script) if script else None   # None for demo runs
        self.started_at = clock()
        self.baseline = Baseline()
        self.strategies = make_strategies()
        self.gates = {name: PolicyGate(POLICY, INTERVENTION_STRESS, INTERVENTION_TICKS, INTERVENTION_COOLDOWN_SEC)
                      for name in self.strategies}
        self.pending_eval = None
        self.noise = {}
        self.logger = ComparisonLogger(COMPARISON_DIR, self.run_id, {
            "run_id": self.run_id,
            "kind": kind,
            "driver": driver,
            "driver_mode": FUSION_DRIVER,
            "interview_type": interview_type,
            "adaptive": adaptive,
            "started_at": datetime.now().isoformat(timespec="seconds"),
            "baseline_seconds": BASELINE_SECONDS,
        }, self.strategies, TICK_SECONDS)

    @property
    def question_index(self):
        return self.flow.index if self.flow else 0


# Shared state, touched by the MQTT network thread and the tick loop
lock = threading.Lock()
sources = {s: {"status": "missing", "data": None, "last_seen": 0.0, "confidence": 0.0} for s in SOURCES}
run = None
last_session = None           # session/state of the last finished session
robot = RobotLink()
command_counter = 0
last_tick_time = 0.0
warned_topics = set()


def pick_driver():
    if FUSION_DRIVER != "ab":
        return FUSION_DRIVER
    counts = completed_runs_by_driver(COMPARISON_DIR)
    fewest = min(counts.get(m, 0) for m in AB_METHODS)
    return random.choice([m for m in AB_METHODS if counts.get(m, 0) == fewest])


def start_run(kind, interview_type=None, adaptive=True, script: Script | None = None):
    global run
    if run is not None:
        finish_run()
    run = Run(kind, pick_driver(), interview_type, adaptive, script)
    print(f"[RUN] Started {run.run_id} | driver={run.driver} (mode {FUSION_DRIVER}) | "
          f"adaptive={adaptive} | collecting {BASELINE_SECONDS:.0f}s baseline...")


def finish_run():
    global run
    if run is None:
        return
    run.phase = "finished"
    summary = run.logger.close({
        "ended_at": datetime.now().isoformat(timespec="seconds"),
        "questions_asked": run.question_index + 1 if run.flow and run.flow.started else 0,
        "sensor_noise": run.noise,
    })
    print(f"[RUN] Finished {run.run_id} -> {run.logger.dir}")
    for name, stats in summary["methods"].items():
        marker = "*" if name == run.driver else " "
        print(f"   {marker} {name:9s} mean stress {stats['mean_stress']}  jitter {stats['jitter']}  "
              f"would trigger {stats['would_trigger']}")
    run = None


# --------------------------------------------------------------------------- MQTT output

def envelope(data, status="ok"):
    return {
        "v": CONTRACT_VERSION, "source": "hub", "device": "fusion_engine",
        "timestamp": clock(), "status": status, "mock": False, "data": data,
    }


def session_state():
    if run is not None and run.kind == "session":
        return {
            "session_id": run.run_id, "phase": run.phase, "interview_type": run.interview_type,
            "adaptive": run.adaptive, "question_index": run.flow.index,
            "question_count": len(run.flow.script.questions), "question_text": run.flow.question_text,
            "fusion_method": run.driver,
        }
    return last_session or {
        "session_id": None, "phase": "idle", "interview_type": None,
        "adaptive": None, "question_index": None, "question_count": None, "question_text": None,
    }


def publish_session_state(client):
    client.publish("session/state", json.dumps(envelope(session_state())), qos=1, retain=True)


def send_robot_command(client, action: str, text: str | None = None, animation: str | None = None,
                       speech_rate: float | None = None, **extra) -> str:
    """Publish robot/command. `extra` fields are ignored by the bridge, but kept in the recordings."""
    global command_counter
    command_counter += 1
    command_id = f"c-{command_counter:04d}"
    client.publish("robot/command", json.dumps(envelope({
        "command_id": command_id, "action": action, "text": text,
        "animation": animation, "speech_rate": speech_rate,
        "session_id": run.run_id if run is not None and run.kind == "session" else None,
        **extra,
    })), qos=1)
    return command_id


# --------------------------------------------------------------------------- interview flow

def advance_interview(client) -> None:
    """Let the robot say its next line once it is free; end the session after the closing line."""
    if run is None or run.flow is None or run.phase != "interview" or not robot.ready:
        return
    if run.flow.done:
        # Only now: the bridge silences the robot when it sees "finished"
        finish_session(client)
        return
    line = run.flow.take_line()
    if line is not None:
        say_line(client, line)


def say_line(client, line: Line) -> None:
    command_id = send_robot_command(client, "say", line.text, LINE_ANIMATION[line.kind], 1.0,
                                    intent=line.kind.upper(), question_index=line.index)
    robot.sent(command_id, line, clock())
    label = line.kind if line.index is None else f"question {line.index + 1}/{len(run.flow.script.questions)}"
    print(f"[INTERVIEW] {label} {command_id}: {line.text}")
    publish_session_state(client)


def next_question(client) -> None:
    if run.phase != "interview" or not run.flow.waiting_for_answer:
        print("[INTERVIEW] Ignoring next_question: no question is open right now")
    elif not robot.ready:
        print(f"[INTERVIEW] Ignoring next_question: the robot is not idle ({robot.state})")
    else:
        run.flow.advance()
        advance_interview(client)


def finish_session(client) -> None:
    global last_session
    run.flow.question_text = None
    last_session = dict(session_state(), phase="finished")
    finish_run()
    publish_session_state(client)


def start_session(client, interview_type: str | None, adaptive: bool) -> None:
    try:
        script = load_script(interview_type)
    except (OSError, ValueError) as e:
        print(f"[SESSION] Not started: {e}")
        return
    if run is not None and run.kind == "session":
        stop_session(client)  # so the old session also gets its "finished"
    start_run("session", interview_type, adaptive, script)
    publish_session_state(client)


def stop_session(client) -> None:
    print("[SESSION] Stopped")
    send_robot_command(client, "stop")
    robot.forget_speech()
    finish_session(client)


# --------------------------------------------------------------------------- MQTT input

def handle_telemetry(source, packet, now):
    if source not in sources:
        return
    entry = sources[source]
    entry["last_seen"] = now
    entry["status"] = packet.get("status", "error")
    data = packet.get("data") if entry["status"] == "ok" else None
    entry["data"] = data
    entry["confidence"] = sensor_confidence(source, data) if data else 0.0
    if data and run is not None:
        run.baseline.add(source, data, now)


def handle_robot_status(client, packet):
    data = packet.get("data") or {}
    lost_line = robot.on_status(data.get("state", "offline"), data.get("last_command_id"))
    if lost_line is not None and run is not None and run.flow is not None:
        print(f"[INTERVIEW] Robot went offline during the {lost_line.kind}")
        if lost_line.kind == "closing":
            finish_session(client)
        else:
            run.flow.repeat(lost_line)  # said again as soon as the robot is back
            publish_session_state(client)
    advance_interview(client)


def handle_session_control(client, packet):
    data = packet.get("data") or {}
    command = data.get("command")
    in_session = run is not None and run.kind == "session"
    if command == "start":
        start_session(client, data.get("interview_type"), bool(data.get("adaptive", True)))
    elif command == "stop" and in_session:
        stop_session(client)
    elif command == "next_question" and in_session:
        next_question(client)
    else:
        print(f"[SESSION] Ignoring command {command!r}")


def on_connect(client, userdata, flags, reason_code, properties=None):
    print(f"[FUSION] Connected to broker ({reason_code}). Subscribing...")
    client.subscribe([("telemetry/#", 0), ("robot/status", 1), ("session/control", 1)])
    with lock:
        publish_session_state(client)


def on_message(client, userdata, msg):
    try:
        packet = json.loads(msg.payload.decode())
    except (UnicodeDecodeError, json.JSONDecodeError):
        packet = None
    if not isinstance(packet, dict) or packet.get("v") != CONTRACT_VERSION:
        if msg.topic not in warned_topics:
            warned_topics.add(msg.topic)
            print(f"[FUSION] Ignoring messages on {msg.topic} that do not follow contract v{CONTRACT_VERSION}")
        return
    try:
        with lock:
            if msg.topic.startswith("telemetry/"):
                handle_telemetry(msg.topic.split("/", 1)[1], packet, clock())
            elif msg.topic == "robot/status":
                handle_robot_status(client, packet)
            elif msg.topic == "session/control":
                handle_session_control(client, packet)
    except Exception as e:  # one bad message must not kill the network thread
        print(f"[FUSION ERROR] {msg.topic}: {e!r}")


# --------------------------------------------------------------------------- tick

def current_hr():
    polar = sources["polar"]
    if polar["status"] == "ok" and polar["data"] and clock() - polar["last_seen"] <= STALE_SECONDS:
        return polar["data"].get("hr_bpm")
    return None


def collect_inputs(now):
    statuses, inputs = {}, {}
    for name, entry in sources.items():
        status = entry["status"]
        if status != "missing" and now - entry["last_seen"] > STALE_SECONDS:
            status = "stale"
        statuses[name] = status
        if status != "ok" or not entry["data"] or run is None:
            continue
        fresh = entry["last_seen"] > last_tick_time
        for channel, value in to_channels(name, entry["data"], run.baseline).items():
            inputs[channel] = Reading(clamp(value), entry["confidence"], fresh)
    return statuses, inputs


def evaluate_intervention(client, results, now):
    ev = run.pending_eval
    hr_after = current_hr()
    row = {
        "timestamp": round(ev["time"], 3), "t_rel": run.logger.t_rel(ev["time"]),
        "command_id": ev["command_id"], "driver": run.driver, "mood": ev["mood"],
        "intent": ev["intent"], "confidence": ev["confidence"],
        "hr_before": ev["hr_before"], "hr_after": hr_after,
        "hr_delta": None if ev["hr_before"] is None or hr_after is None else round(hr_after - ev["hr_before"], 1),
    }
    for m in results:
        before, after = ev["stress_before"][m], results[m]["stress"]
        row[f"stress_before_{m}"] = before
        row[f"stress_after_{m}"] = after
        row[f"recovery_{m}"] = round(before - after, 3)
    run.logger.log_intervention(row)
    client.publish("affect/intervention_eval", json.dumps(envelope({"session_id": run.run_id, **row})), qos=1)
    print(f"[RECOVERY] {row['intent']}: stress {ev['stress_before'][run.driver]} -> "
          f"{results[run.driver]['stress']} ({run.driver}), HR delta {row['hr_delta']}")
    run.pending_eval = None


def tick(client):
    global last_tick_time
    now = clock()
    with lock:
        statuses, inputs = collect_inputs(now)
        dt = now - last_tick_time if last_tick_time else TICK_SECONDS
        last_tick_time = now

        if run is None:  # between sessions: report sensor status only
            client.publish("affect/state", json.dumps(envelope({
                "session_id": None, "valence": None, "arousal": None, "stress": None,
                "label": "unknown", "sources": statuses,
            })))
            return

        if run.baseline.update(now):
            run.noise = estimate_channel_noise(run.baseline)
            for strategy in run.strategies.values():
                strategy.calibrate(run.noise)
            print(f"[FUSION] Baseline ready. Sensor noise at rest: {run.noise}")
        if run.phase == "baseline" and run.baseline.ready:
            run.phase = "interview"
            if run.flow is not None:
                run.flow.begin()
                publish_session_state(client)
                if not robot.ready:
                    print(f"[INTERVIEW] Waiting for the robot ({robot.state})")

        lost_command = robot.timed_out(now)
        if lost_command:
            print(f"[INTERVIEW] No answer from the robot to {lost_command}, going on without it")
        advance_interview(client)
        if run is None:  # the closing line just ended the session
            return

        # Interventions only while the user answers a question, never on top of the robot's own lines
        can_act = (run.phase == "interview" and bool(inputs) and robot.ready
                   and (run.flow is None or run.flow.waiting_for_answer))
        results = {}
        for name, strategy in run.strategies.items():
            v, a, extras = strategy.update(inputs, dt)
            mood, probs = classify_circumplex(v, a)
            stress = stress_index(v, a)
            results[name] = {
                "valence": round(v, 3), "arousal": round(a, 3), "stress": stress,
                "mood": mood, "confidence": probs[mood], "probabilities": probs,
                "would_trigger": run.gates[name].check(mood, stress, now, can_act), **extras,
            }

        driver = results[run.driver]
        if run.pending_eval and now >= run.pending_eval["eval_at"]:
            evaluate_intervention(client, results, now)
        if driver["would_trigger"] and run.kind == "session" and run.adaptive and run.pending_eval is None:
            intent, text, animation, rate = POLICY[driver["mood"]]
            command_id = send_robot_command(client, "say", text, animation, rate, intent=intent,
                                            triggered_by=driver["mood"], confidence=driver["confidence"],
                                            stress_before=driver["stress"], fusion_method=run.driver)
            robot.sent(command_id, None, now)
            print(f"[DECISION] {run.driver}: {driver['mood']} ({driver['confidence']}) -> {intent} {command_id}")
            run.pending_eval = {
                "time": now, "eval_at": now + POST_INTERVENTION_DELAY_SEC, "command_id": command_id,
                "intent": intent, "mood": driver["mood"], "confidence": driver["confidence"],
                "stress_before": {m: r["stress"] for m, r in results.items()}, "hr_before": current_hr(),
            }

        session_id = run.run_id if run.kind == "session" else None
        has_input = bool(inputs)
        client.publish("affect/state", json.dumps(envelope({
            "session_id": session_id,
            "valence": driver["valence"] if has_input else None,
            "arousal": driver["arousal"] if has_input else None,
            "stress": driver["stress"] if has_input else None,
            "label": CONTRACT_LABEL.get(driver["mood"], "neutral") if has_input else "unknown",
            "sources": statuses,
            "mood": driver["mood"],
            "probabilities": driver["probabilities"],
            "fusion_method": run.driver,
            "phase": run.phase,
        })))
        client.publish("affect/compare", json.dumps(envelope({
            "session_id": session_id, "driver": run.driver, "phase": run.phase,
            "methods": {m: {k: r[k] for k in r if k != "probabilities"} for m, r in results.items()},
        })))
        run.logger.log_tick(now, run.phase, run.question_index, run.driver, statuses, inputs, current_hr(), results)

        if int(now) % 5 == 0:
            line = "  ".join(f"{'*' if m == run.driver else ''}{m}={r['stress']:.2f}/{r['mood']}" for m, r in results.items())
            print(f"[TICK] {run.phase:9s} {line}")


# --------------------------------------------------------------------------- main

def check_config():
    unknown = [m for m in AB_METHODS if m not in STRATEGIES]
    if FUSION_DRIVER != "ab" and FUSION_DRIVER not in STRATEGIES:
        unknown.append(FUSION_DRIVER)
    if unknown:
        raise SystemExit(f"Unknown fusion method(s) {unknown}; choose from {list(STRATEGIES)} or 'ab'")


def create_client():
    # Unique id: a second engine (e.g. a laptop next to the hub's) must not kick the other off the
    # broker. Both would then send robot commands, so run only one engine per broker during sessions.
    client_id = f"fusion-engine-{uuid.uuid4().hex[:8]}"
    if USE_WSS:
        client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=client_id, transport="websockets")
        client.tls_set()
    else:
        client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=client_id)
    if MQTT_USERNAME:
        client.username_pw_set(MQTT_USERNAME, MQTT_PASSWORD)
    client.on_connect = on_connect
    client.on_message = on_message
    return client


def main():
    check_config()
    client = create_client()
    scheme = "wss" if USE_WSS else "tcp"
    print(f"[FUSION] Connecting to {scheme}://{BROKER_HOST}:{BROKER_PORT}...")
    client.connect(BROKER_HOST, BROKER_PORT, 60)
    client.loop_start()
    print(f"[FUSION] Strategies: {list(STRATEGIES)} | driver mode: {FUSION_DRIVER} | saving to {COMPARISON_DIR}")
    with lock:
        start_run("demo")  # until the app starts a session: affect/state is live, the robot stays quiet
    try:
        while True:
            tick(client)
            time.sleep(TICK_SECONDS)
    except KeyboardInterrupt:
        print("[FUSION] Stopping.")
    finally:
        with lock:
            finish_run()
        client.loop_stop()
        client.disconnect()


if __name__ == "__main__":
    main()
