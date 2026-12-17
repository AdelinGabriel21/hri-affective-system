"""Tests for the interview flow and the intervention rules: no broker, robot or sensors needed.

    python -m unittest test_interview
"""
import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

os.environ.update(COMPARISON_DIR=tempfile.mkdtemp(prefix="interview_test_"), FUSION_DRIVER="fuzzy", BASELINE_SECONDS="60")
import fusion_engine as fe  # noqa: E402  (env must be set first)
from interview import load_script  # noqa: E402

SCRIPT = load_script("software_junior")
CALM = {"hr_bpm": 72, "rmssd_ms": 45, "contact": True}, {"face_detected": True, "emotion_confidence": 0.9, "valence": 0.1, "arousal": 0.0}
STRESSED = {"hr_bpm": 100, "rmssd_ms": 20, "contact": True}, {"face_detected": True, "emotion_confidence": 0.9, "valence": -0.6, "arousal": 0.8}


class HubTest(unittest.TestCase):
    """Plays app, robot and sensors against the real engine, with a fake clock and broker."""

    def setUp(self):
        self.now = 1_000_000.0
        fe.clock = lambda: self.now
        fe.run, fe.last_session, fe.robot = None, None, fe.RobotLink()
        self.published = []
        self.log = io.StringIO()
        redirect = contextlib.redirect_stdout(self.log)
        redirect.__enter__()
        self.addCleanup(redirect.__exit__, None, None, None)
        self.addCleanup(lambda: fe.finish_run())  # closes the run's log files

    def publish(self, topic, payload, qos=0, retain=False):  # what the engine calls on its MQTT client
        self.published.append((topic, json.loads(payload)["data"]))

    def send(self, topic, data):
        packet = {"v": 1, "source": "test", "timestamp": self.now, "status": "ok", "mock": True, "data": data}
        fe.on_message(self, None, SimpleNamespace(topic=topic, payload=json.dumps(packet).encode()))

    def robot(self, state, command_id=None):
        if command_id is None and self.commands:
            command_id = self.commands[-1]["command_id"]
        self.send("robot/status", {"state": state, "last_command_id": command_id})

    def ticks(self, seconds, sensors=CALM):
        for _ in range(seconds):
            self.now += 1
            self.send("telemetry/polar", sensors[0])
            self.send("telemetry/cv", sensors[1])
            fe.tick(self)

    def speak(self):
        """The robot carries out the last command."""
        self.robot("speaking")
        self.ticks(3)
        self.robot("idle")

    def next(self):
        self.send("session/control", {"command": "next_question"})

    def start(self, adaptive=True, until_question=True):
        self.robot("idle")
        self.send("session/control", {"command": "start", "interview_type": "software_junior", "adaptive": adaptive})
        if until_question:
            self.ticks(61)
            self.speak()  # intro
            self.speak()  # first question

    @property
    def commands(self):
        return [d for t, d in self.published if t == "robot/command"]

    @property
    def texts(self):
        return [c["text"] for c in self.commands]

    @property
    def interventions(self):
        return [c for c in self.commands if "triggered_by" in c]

    @property
    def state(self):
        return [d for t, d in self.published if t == "session/state"][-1]

    # ---- order of the interview

    def test_intro_then_first_question(self):
        self.start(until_question=False)
        self.assertEqual((self.state["phase"], self.state["question_count"], self.state["question_text"]), ("baseline", 6, None))
        self.ticks(59)
        self.assertEqual(self.commands, [])
        self.ticks(2)
        self.assertEqual(self.texts, [SCRIPT.intro])
        self.assertEqual((self.state["phase"], self.state["question_text"]), ("interview", None))
        self.robot("speaking")
        self.ticks(5)
        self.assertEqual(len(self.commands), 1, "the first question must wait for the intro")
        self.robot("idle")
        self.assertEqual(self.texts, [SCRIPT.intro, SCRIPT.questions[0]])
        self.assertEqual((self.state["question_index"], self.state["question_text"]), (0, SCRIPT.questions[0]))

    def test_whole_interview_finishes_after_the_closing_line(self):
        self.start(adaptive=False)
        for index in range(1, 6):
            self.next()
            self.assertEqual((self.state["question_index"], self.state["question_text"]), (index, SCRIPT.questions[index]))
            self.speak()
        self.next()
        self.assertEqual(self.texts[-1], SCRIPT.closing)
        self.robot("speaking")
        self.assertEqual(self.state["phase"], "interview", "the bridge would cut the closing line off")
        self.next()
        self.robot("idle")
        self.assertEqual((self.state["phase"], self.state["question_index"]), ("finished", 5))
        self.assertEqual(self.texts, [SCRIPT.intro, *SCRIPT.questions, SCRIPT.closing])

    def test_next_is_ignored_while_the_robot_is_busy(self):
        self.start()
        self.next()
        self.next()  # sent before the robot reported "speaking": robot/status still says idle
        self.robot("speaking")
        self.next()
        self.assertEqual(self.state["question_index"], 1)
        self.assertEqual(self.log.getvalue().count("Ignoring next_question: the robot is not idle"), 2)

    def test_next_is_ignored_during_the_baseline(self):
        self.start(until_question=False)
        self.next()
        self.assertEqual((self.state["phase"], self.state["question_index"]), ("baseline", 0))
        self.assertIn("Ignoring next_question", self.log.getvalue())

    def test_stop_silences_the_robot_first(self):
        self.start()
        self.next()
        self.robot("speaking")
        before = len(self.published)
        self.send("session/control", {"command": "stop"})
        (first, command), (second, state) = self.published[before:]
        self.assertEqual((first, command["action"]), ("robot/command", "stop"))
        self.assertEqual((second, state["phase"], state["question_text"]), ("session/state", "finished", None))
        self.assertEqual(command["session_id"], state["session_id"])

    def test_unknown_interview_type_does_not_start(self):
        self.send("session/control", {"command": "start", "interview_type": "../secret", "adaptive": True})
        self.assertIsNone(fe.run)
        self.assertIn("Not started", self.log.getvalue())

    # ---- unreliable robot

    def test_question_is_repeated_after_the_robot_dropped_out(self):
        self.start()
        self.next()
        self.robot("speaking")
        self.robot("offline")
        self.ticks(20)
        self.assertIsNone(self.state["question_text"])
        self.assertEqual(self.texts.count(SCRIPT.questions[1]), 1)
        self.robot("idle", "none")
        self.assertEqual(self.texts.count(SCRIPT.questions[1]), 2)
        self.assertEqual(self.state["question_text"], SCRIPT.questions[1])

    def test_a_lost_command_does_not_block_the_interview(self):
        self.start()
        self.next()  # the robot never reacts
        self.ticks(11)
        self.next()
        self.assertEqual(self.state["question_index"], 2)

    def test_interview_waits_for_a_robot_that_connects_late(self):
        self.send("session/control", {"command": "start", "interview_type": "software_junior", "adaptive": True})
        self.ticks(80)
        self.assertEqual(self.commands, [])
        self.robot("idle")
        self.assertEqual(self.texts, [SCRIPT.intro])

    # ---- adaptive interventions

    def test_interventions_need_idle_robot_and_keep_the_cooldown(self):
        self.start()
        self.robot("speaking")
        self.ticks(10, STRESSED)
        self.assertEqual(self.interventions, [])
        self.robot("idle")
        times = []
        for _ in range(100):
            self.ticks(1, STRESSED)
            if len(self.interventions) > len(times):
                times.append(self.now)
                self.robot("speaking")
                self.robot("idle")
        self.assertGreaterEqual(len(times), 3)
        self.assertTrue(all(b - a >= fe.INTERVENTION_COOLDOWN_SEC for a, b in zip(times, times[1:])), times)

    def test_the_robot_stays_quiet_without_clear_stress(self):
        body = CALM[0]
        face = {"face_detected": True, "emotion_confidence": 0.9}
        moods = {
            "calm": CALM,
            "slightly negative face": (body, {**face, "valence": -0.3, "arousal": 0.0}),
            "happy": (body, {**face, "valence": 0.8, "arousal": 0.4}),
            "happy and excited": (STRESSED[0], {**face, "valence": 0.9, "arousal": 0.8}),
        }
        for name, sensors in moods.items():
            with self.subTest(name):
                self.start()
                self.ticks(90, sensors)
                self.assertEqual(self.interventions, [])

    def test_the_user_gets_time_to_answer_before_the_robot_steps_in(self):
        self.start()
        self.robot("speaking")
        self.ticks(20, STRESSED)
        self.robot("idle")
        self.ticks(fe.INTERVENTION_TICKS - 1, STRESSED)
        self.assertEqual(self.interventions, [])
        self.ticks(1, STRESSED)
        self.assertEqual([c["intent"] for c in self.interventions], ["SOOTHE"])

    def test_non_adaptive_sessions_and_demo_runs_never_intervene(self):
        self.start(adaptive=False)
        self.ticks(100, STRESSED)
        self.assertEqual(self.interventions, [])
        self.send("session/control", {"command": "stop"})
        fe.start_run("demo")
        self.ticks(61)
        self.ticks(60, STRESSED)
        self.assertEqual(self.interventions, [])


class ScriptTest(unittest.TestCase):
    def load(self, content: str):
        folder = Path(tempfile.mkdtemp())
        (folder / "x.json").write_text(content, encoding="utf-8")
        return load_script("x", folder)

    def test_errors_name_the_problem(self):
        for content, reason in [
            ('{"intro": "a",}', "not valid JSON"),
            ('{"intro": "a", "questions": [], "closing": "c"}', "at least one question"),
            ('{"intro": "a", "questions": ["q", " "], "closing": "c"}', "question 2"),
            ('{"intro": "a", "questions": ["q"]}', "closing"),
        ]:
            with self.assertRaisesRegex(ValueError, reason):
                self.load(content)


if __name__ == "__main__":
    unittest.main()
