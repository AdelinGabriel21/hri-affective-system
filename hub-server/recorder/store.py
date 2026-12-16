"""SQLite storage of the session recorder: what is written, and which session a message belongs to."""
import json
import os
import sqlite3
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parent / ".env")

DB_PATH = Path(os.getenv("RECORDER_DB") or Path(__file__).resolve().parent / "sessions.db")

SCHEMA = """
CREATE TABLE IF NOT EXISTS messages (
    id          INTEGER PRIMARY KEY,
    received_at REAL NOT NULL,          -- Unix seconds, recorder clock
    topic       TEXT NOT NULL,
    session_id  TEXT,                   -- NULL outside a session
    source      TEXT,
    status      TEXT,
    mock        INTEGER,                -- 1 = simulated data
    payload     TEXT NOT NULL           -- the message exactly as received
);
CREATE INDEX IF NOT EXISTS messages_by_session ON messages (session_id, topic, received_at);
CREATE INDEX IF NOT EXISTS messages_by_topic ON messages (topic, id);
CREATE TABLE IF NOT EXISTS sessions (
    session_id     TEXT PRIMARY KEY,
    interview_type TEXT,
    adaptive       INTEGER,
    started_at     REAL NOT NULL,
    finished_at    REAL                 -- NULL while running, or if the hub never finished it
);
"""


def open_db(path: Path = DB_PATH) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    # WAL: summarize.py can read while the recorder writes, and a crash loses at most the last moments
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.executescript(SCHEMA)
    return conn


def parse_envelope(payload: str) -> dict:
    """The envelope, or {} for anything that is not a JSON object (it is stored anyway)."""
    try:
        packet = json.loads(payload)
    except json.JSONDecodeError:
        return {}
    return packet if isinstance(packet, dict) else {}


class SessionStore:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn
        self.current_session: str | None = None   # from the latest session/state, only while it runs

    def record(self, topic: str, payload: str, retained: bool, received_at: float) -> None:
        envelope = parse_envelope(payload)
        data = envelope.get("data")
        data = data if isinstance(data, dict) else {}
        with self.conn:  # one transaction per message
            if topic == "session/state":
                self._track_session(data, _number(envelope.get("timestamp")) if retained else None, received_at)
            # The broker repeats retained messages on every reconnect; only new ones are data
            if not (retained and payload == self._last_payload(topic)):
                session_id = _text(data.get("session_id")) or self.current_session
                mock = envelope.get("mock")
                self.conn.execute(
                    "INSERT INTO messages (received_at, topic, session_id, source, status, mock, payload) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (received_at, topic, session_id, _text(envelope.get("source")), _text(envelope.get("status")),
                     int(mock) if isinstance(mock, bool) else None, payload))

    def _last_payload(self, topic: str) -> str | None:
        row = self.conn.execute("SELECT payload FROM messages WHERE topic = ? ORDER BY id DESC LIMIT 1", (topic,)).fetchone()
        return row[0] if row else None

    def _track_session(self, data: dict, sent_at: float | None, received_at: float) -> None:
        """Follow session/state. `sent_at` is set for retained messages: those happened before we connected."""
        session_id, phase = _text(data.get("session_id")), data.get("phase")
        running = session_id is not None and phase in ("baseline", "interview")
        when = sent_at or received_at
        if running and session_id != self.current_session:
            adaptive = data.get("adaptive")
            cursor = self.conn.execute(
                "INSERT OR IGNORE INTO sessions (session_id, interview_type, adaptive, started_at) VALUES (?, ?, ?, ?)",
                (session_id, _text(data.get("interview_type")), int(adaptive) if isinstance(adaptive, bool) else None, when))
            print(f"[RECORDER] Session {session_id} {'started' if cursor.rowcount else 'continues'} (adaptive={adaptive})")
        elif phase == "finished":
            cursor = self.conn.execute(
                "UPDATE sessions SET finished_at = ? WHERE session_id = ? AND finished_at IS NULL", (when, session_id))
            if cursor.rowcount:
                print(f"[RECORDER] Session {session_id} finished")
        self.current_session = session_id if running else None


def _text(value: object) -> str | None:
    return value if isinstance(value, str) else None


def _number(value: object) -> float | None:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None
