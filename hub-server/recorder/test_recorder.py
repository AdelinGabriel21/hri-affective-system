"""Tests for the recorder: no broker needed.

    python -m unittest test_recorder
"""
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

import summarize
from store import SessionStore, open_db


def message(data: dict | None, source: str = "hub", mock: bool = False, timestamp: float = 0.0) -> str:
    return json.dumps({"v": 1, "source": source, "device": "x", "timestamp": timestamp, "status": "ok", "mock": mock, "data": data})


def state(phase: str, session_id: str | None = "s1", timestamp: float = 0.0) -> str:
    return message({"session_id": session_id, "phase": phase, "interview_type": "software_junior", "adaptive": True}, timestamp=timestamp)


class RecorderTest(unittest.TestCase):
    def setUp(self):
        self.conn = open_db(Path(tempfile.mkdtemp()) / "test.db")
        self.addCleanup(self.conn.close)
        self.store = SessionStore(self.conn)
        redirect = contextlib.redirect_stdout(io.StringIO())
        redirect.__enter__()
        self.addCleanup(redirect.__exit__, None, None, None)

    def rows(self, sql: str) -> list[tuple]:
        return self.conn.execute(sql).fetchall()

    def test_messages_get_the_session_from_the_envelope_or_the_running_session(self):
        polar = message({"hr_bpm": 70}, source="polar", mock=True)
        self.store.record("telemetry/polar", polar, False, 1)
        self.store.record("session/state", state("baseline"), False, 2)
        self.store.record("telemetry/polar", polar, False, 3)
        self.store.record("robot/command", message({"session_id": "other"}), False, 4)
        self.store.record("session/state", state("finished"), False, 5)
        self.store.record("telemetry/polar", polar, False, 6)
        self.assertEqual([r[0] for r in self.rows("SELECT session_id FROM messages ORDER BY id")],
                         [None, "s1", "s1", "other", "s1", None])
        self.assertEqual(self.rows("SELECT source, status, mock, payload FROM messages WHERE id = 1"), [("polar", "ok", 1, polar)])
        self.assertEqual(self.rows("SELECT * FROM sessions"), [("s1", "software_junior", 1, 2.0, 5.0)])

    def test_reconnecting_does_not_store_retained_messages_twice(self):
        baseline, interview = state("baseline"), state("interview", timestamp=15)
        self.store.record("session/state", baseline, False, 10)
        self.store.record("session/state", baseline, True, 12)    # reconnect, nothing changed
        self.store.record("session/state", interview, True, 20)   # reconnect, changed in the meantime
        self.assertEqual(self.rows("SELECT payload FROM messages"), [(baseline,), (interview,)])
        self.assertEqual(self.rows("SELECT started_at FROM sessions"), [(10.0,)])

    def test_session_finished_while_the_recorder_was_down(self):
        self.store.record("session/state", state("interview"), False, 10)
        SessionStore(self.conn).record("session/state", state("finished", timestamp=50), True, 90)
        self.assertEqual(self.rows("SELECT finished_at FROM sessions"), [(50.0,)])

    def test_broken_messages_are_kept(self):
        for payload in ("not json", "[1]", '{"v": 1, "data": 5, "mock": "yes"}'):
            self.store.record("telemetry/cv", payload, False, 1)
        self.assertEqual(self.rows("SELECT COUNT(*), MAX(mock) FROM messages"), [(3, None)])

    def test_summary_counts_and_gaps(self):
        self.store.record("session/state", state("baseline"), False, 100)
        for t in [101, 102, 103, 109, 110]:
            self.store.record("affect/state", message({"session_id": "s1"}), False, t)
        self.store.record("session/state", state("finished"), False, 111)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            summarize.summarize(self.conn, "s1")
        self.assertRegex(out.getvalue(), r"affect/state +5\n")
        self.assertIn("telemetry/polar                0  <- none recorded", out.getvalue())
        self.assertIn("in affect/state: 1", out.getvalue())
        self.assertIn("6.0 s, 0:03 min after the start", out.getvalue())
        self.assertIn("Duration   0:11 min", out.getvalue())


if __name__ == "__main__":
    unittest.main()
