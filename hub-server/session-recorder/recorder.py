import json
import os
import sqlite3
import time
import paho.mqtt.client as mqtt

DB_PATH = os.getenv("SESSION_DB_PATH", "/opt/hri-hub/sessions.db")
BROKER_HOST = os.getenv("MQTT_HOST", "localhost")
BROKER_PORT = int(os.getenv("MQTT_PORT", 1883))


def init_db():
    conn = sqlite3.connect(DB_PATH)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS affect_timeline (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id TEXT,
            phase TEXT,
            valence REAL,
            arousal REAL,
            stress REAL,
            baseline_stress REAL,
            stress_delta REAL,
            mood TEXT,
            question_id TEXT,
            timestamp REAL
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS robot_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id TEXT,
            action TEXT,
            triggered_by TEXT,
            stress_before REAL,
            speech TEXT,
            timestamp REAL
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS intervention_evaluations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id TEXT,
            action TEXT,
            stress_before REAL,
            stress_after REAL,
            recovery_delta REAL,
            timestamp REAL
        )
    """)
    conn.commit()
    conn.close()


current_question = "intro"


def on_connect(client, userdata, flags, rc, properties=None):
    print(f"[RECORDER] Connected ({rc}). Recording session telemetry...")
    client.subscribe([
        ("affect/state", 0),
        ("affect/intervention_eval", 1),
        ("robot/command", 1),
        ("session/question", 1),
    ])


def on_message(client, userdata, msg):
    global current_question
    try:
        data = json.loads(msg.payload.decode())
        conn = sqlite3.connect(DB_PATH)

        if msg.topic == "session/question":
            current_question = data.get("question_id", current_question)

        elif msg.topic == "affect/state":
            conn.execute(
                """INSERT INTO affect_timeline
                   (session_id, phase, valence, arousal, stress, baseline_stress, stress_delta, mood, question_id, timestamp)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    data.get("session_id", "default"),
                    data.get("phase", "interview"),
                    data.get("valence", 0.0),
                    data.get("arousal", 0.0),
                    data.get("stress", 0.0),
                    data.get("baseline_stress", 0.0),
                    data.get("stress_delta", 0.0),
                    data.get("mood", "neutral"),
                    current_question,
                    data.get("timestamp", time.time()),
                ),
            )

        elif msg.topic == "robot/command":
            conn.execute(
                """INSERT INTO robot_events
                   (session_id, action, triggered_by, stress_before, speech, timestamp)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (
                    data.get("session_id", "default"),
                    data.get("action"),
                    data.get("triggered_by"),
                    data.get("stress_before", 0.0),
                    data.get("speech"),
                    data.get("timestamp", time.time()),
                ),
            )

        elif msg.topic == "affect/intervention_eval":
            conn.execute(
                """INSERT INTO intervention_evaluations
                   (session_id, action, stress_before, stress_after, recovery_delta, timestamp)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (
                    data.get("session_id", "default"),
                    data.get("action"),
                    data.get("stress_before", 0.0),
                    data.get("stress_after", 0.0),
                    data.get("recovery_delta", 0.0),
                    data.get("timestamp", time.time()),
                ),
            )

        conn.commit()
        conn.close()
    except Exception as e:
        print(f"[RECORDER ERROR]: {e}")


def main():
    init_db()
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="session-recorder")
    client.on_connect = on_connect
    client.on_message = on_message
    client.connect(BROKER_HOST, BROKER_PORT, 60)
    client.loop_forever()


if __name__ == "__main__":
    main()