"""Session recorder: stores the hub's outputs in SQLite (contract v1, see docs/protocol_spec.md).

Tables
    affect_timeline           affect/state: the driving fusion method's output, 1 row per second
    fusion_comparison         affect/compare: every fusion method's output, 1 row per method per second
    robot_events              robot/command
    intervention_evaluations  affect/intervention_eval: stress before/after each robot reaction

The fusion engine also writes CSV/JSON per session (fusion-engine/comparisons/); this database
is the hub-side copy that the app or a dashboard can query.
"""
import json
import os
import sqlite3
import time
import uuid

import paho.mqtt.client as mqtt
from dotenv import load_dotenv

load_dotenv()

DB_PATH = os.getenv("SESSION_DB_PATH", "/opt/hri-hub/sessions.db")
BROKER_HOST = os.getenv("MQTT_HOST", "localhost")
BROKER_PORT = int(os.getenv("MQTT_PORT", 1883))
USE_WSS = os.getenv("MQTT_USE_WSS", "false").lower() == "true" or BROKER_PORT == 443
MQTT_USERNAME = os.getenv("MQTT_USERNAME") or None
MQTT_PASSWORD = os.getenv("MQTT_PASSWORD") or None

CONTRACT_VERSION = 1
NO_SESSION = "no_session"     # data recorded while no session was running (demo mode)

TABLES = {
    "affect_timeline": {
        "session_id": "TEXT", "phase": "TEXT", "valence": "REAL", "arousal": "REAL",
        "stress": "REAL", "baseline_stress": "REAL", "stress_delta": "REAL", "mood": "TEXT",
        "question_id": "TEXT", "timestamp": "REAL",
        # added for contract v1 / fusion comparison
        "label": "TEXT", "fusion_method": "TEXT", "sources": "TEXT",
    },
    "fusion_comparison": {
        "session_id": "TEXT", "phase": "TEXT", "driver": "TEXT", "method": "TEXT",
        "valence": "REAL", "arousal": "REAL", "stress": "REAL", "mood": "TEXT",
        "confidence": "REAL", "would_trigger": "INTEGER", "extras": "TEXT",
        "question_id": "TEXT", "timestamp": "REAL",
    },
    "robot_events": {
        "session_id": "TEXT", "action": "TEXT", "triggered_by": "TEXT", "stress_before": "REAL",
        "speech": "TEXT", "timestamp": "REAL",
        "command_id": "TEXT", "intent": "TEXT", "animation": "TEXT", "confidence": "REAL",
        "fusion_method": "TEXT",
    },
    "intervention_evaluations": {
        "session_id": "TEXT", "action": "TEXT", "stress_before": "REAL", "stress_after": "REAL",
        "recovery_delta": "REAL", "timestamp": "REAL",
        "command_id": "TEXT", "fusion_method": "TEXT", "hr_before": "REAL", "hr_after": "REAL",
        "hr_delta": "REAL", "all_methods": "TEXT",
    },
}


def init_db():
    conn = sqlite3.connect(DB_PATH)
    for table, columns in TABLES.items():
        conn.execute(f"CREATE TABLE IF NOT EXISTS {table} (id INTEGER PRIMARY KEY AUTOINCREMENT)")
        existing = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
        for name, sql_type in columns.items():
            if name not in existing:  # also upgrades databases created by the first recorder
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {sql_type}")
    conn.commit()
    return conn


def insert(conn, table, row):
    names = ", ".join(row)
    marks = ", ".join("?" for _ in row)
    conn.execute(f"INSERT INTO {table} ({names}) VALUES ({marks})", list(row.values()))


conn = None
current_question = None


def on_connect(client, userdata, flags, reason_code, properties=None):
    print(f"[RECORDER] Connected ({reason_code}). Recording to {DB_PATH}")
    client.subscribe([
        ("affect/state", 0),
        ("affect/compare", 0),
        ("affect/intervention_eval", 1),
        ("robot/command", 1),
        ("session/state", 1),
    ])


def on_message(client, userdata, msg):
    global current_question
    try:
        packet = json.loads(msg.payload.decode())
    except (UnicodeDecodeError, json.JSONDecodeError):
        return
    if not isinstance(packet, dict) or packet.get("v") != CONTRACT_VERSION:
        return
    data = packet.get("data") or {}
    ts = packet.get("timestamp", time.time())
    session_id = data.get("session_id") or NO_SESSION

    try:
        if msg.topic == "session/state":
            index = data.get("question_index")
            current_question = None if index is None else str(index)
            return

        if msg.topic == "affect/state":
            insert(conn, "affect_timeline", {
                "session_id": session_id, "phase": data.get("phase"),
                "valence": data.get("valence"), "arousal": data.get("arousal"),
                "stress": data.get("stress"), "mood": data.get("mood"), "label": data.get("label"),
                "fusion_method": data.get("fusion_method"), "sources": json.dumps(data.get("sources")),
                "question_id": current_question, "timestamp": ts,
            })

        elif msg.topic == "affect/compare":
            core = {"valence", "arousal", "stress", "mood", "confidence", "would_trigger"}
            for method, r in (data.get("methods") or {}).items():
                insert(conn, "fusion_comparison", {
                    "session_id": session_id, "phase": data.get("phase"), "driver": data.get("driver"),
                    "method": method, "valence": r.get("valence"), "arousal": r.get("arousal"),
                    "stress": r.get("stress"), "mood": r.get("mood"), "confidence": r.get("confidence"),
                    "would_trigger": int(bool(r.get("would_trigger"))),
                    "extras": json.dumps({k: v for k, v in r.items() if k not in core}),
                    "question_id": current_question, "timestamp": ts,
                })

        elif msg.topic == "robot/command":
            insert(conn, "robot_events", {
                "session_id": session_id, "command_id": data.get("command_id"),
                "action": data.get("action"), "intent": data.get("intent"),
                "triggered_by": data.get("triggered_by"), "confidence": data.get("confidence"),
                "stress_before": data.get("stress_before"), "speech": data.get("text"),
                "animation": data.get("animation"), "fusion_method": data.get("fusion_method"),
                "timestamp": ts,
            })

        elif msg.topic == "affect/intervention_eval":
            driver = data.get("driver")
            per_method = {k: v for k, v in data.items()
                          if k.startswith(("stress_before_", "stress_after_", "recovery_"))}
            insert(conn, "intervention_evaluations", {
                "session_id": session_id, "command_id": data.get("command_id"),
                "action": data.get("intent"), "fusion_method": driver,
                "stress_before": data.get(f"stress_before_{driver}"),
                "stress_after": data.get(f"stress_after_{driver}"),
                "recovery_delta": data.get(f"recovery_{driver}"),
                "hr_before": data.get("hr_before"), "hr_after": data.get("hr_after"),
                "hr_delta": data.get("hr_delta"), "all_methods": json.dumps(per_method),
                "timestamp": ts,
            })
        else:
            return
        conn.commit()
    except Exception as e:  # one bad message must not stop the recording
        print(f"[RECORDER ERROR] {msg.topic}: {e!r}")


def create_client():
    client_id = f"session-recorder-{uuid.uuid4().hex[:8]}"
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
    global conn
    conn = init_db()
    client = create_client()
    print(f"[RECORDER] Connecting to {'wss' if USE_WSS else 'tcp'}://{BROKER_HOST}:{BROKER_PORT}...")
    client.connect(BROKER_HOST, BROKER_PORT, 60)
    try:
        client.loop_forever()
    except KeyboardInterrupt:
        print("[RECORDER] Stopping.")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
