"""Interview flow (story B6): what the robot says, in which order, and when it is free to speak.

Pure logic without MQTT, used by fusion_engine.py. Check a question file after editing it:

    python interview.py software_junior
"""
import json
import sys
from collections import deque
from dataclasses import dataclass
from pathlib import Path

QUESTIONS_DIR = Path(__file__).resolve().parent / "questions"

ACK_TIMEOUT_SEC = 10.0      # no reaction to a command for this long: it was lost
SPEECH_TIMEOUT_SEC = 60.0   # the robot never reported idle again: stop waiting for it


@dataclass(frozen=True)
class Script:
    intro: str
    questions: tuple[str, ...]
    closing: str


def load_script(interview_type: str | None, folder: Path = QUESTIONS_DIR) -> Script:
    """Read questions/<interview_type>.json; raises ValueError with a readable reason."""
    available = sorted(p.stem for p in folder.glob("*.json"))
    if interview_type not in available:  # also keeps paths like "../x" from the network out
        raise ValueError(f"no questions for interview type {interview_type!r}, available: {available}")
    name = f"{interview_type}.json"
    try:
        raw = json.loads((folder / name).read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise ValueError(f"{name} is not valid JSON: {e}") from e
    if not isinstance(raw, dict):
        raise ValueError(f"{name}: expected an object with intro, questions and closing")

    questions = raw.get("questions")
    if not isinstance(questions, list) or not questions:
        raise ValueError(f"{name}: \"questions\" must be a list with at least one question")
    texts = {"intro": raw.get("intro"), "closing": raw.get("closing"),
             **{f"question {i}": q for i, q in enumerate(questions, 1)}}
    for label, text in texts.items():
        if not isinstance(text, str) or not text.strip():
            raise ValueError(f"{name}: {label} must be a non-empty text")
    return Script(raw["intro"], tuple(questions), raw["closing"])


@dataclass(frozen=True)
class Line:
    kind: str            # "intro", "question" or "closing"
    text: str
    index: int | None = None


class InterviewFlow:
    """The robot's lines of one session. The engine takes the next one whenever the robot is free."""

    def __init__(self, script: Script):
        self.script = script
        self.index = 0                          # current question, 0-based
        self.question_text: str | None = None   # set once the robot starts asking it
        self.closing = False
        self._queue: deque[Line] = deque()

    def begin(self) -> None:
        self._queue.extend([Line("intro", self.script.intro), self._question(0)])

    def _question(self, index: int) -> Line:
        return Line("question", self.script.questions[index], index)

    @property
    def started(self) -> bool:
        """At least the first question was asked."""
        return self.index > 0 or self.question_text is not None or self.closing

    @property
    def waiting_for_answer(self) -> bool:
        """A question was asked and nothing else is queued: the user's turn."""
        return self.question_text is not None and not self._queue

    @property
    def done(self) -> bool:
        return self.closing and not self._queue

    def advance(self) -> None:
        """Queue the next question, or the closing line after the last one."""
        if self.index + 1 < len(self.script.questions):
            self._queue.append(self._question(self.index + 1))
        else:
            self.closing = True
            self._queue.append(Line("closing", self.script.closing))

    def take_line(self) -> Line | None:
        if not self._queue:
            return None
        line = self._queue.popleft()
        self.question_text = line.text if line.kind == "question" else None
        if line.index is not None:
            self.index = line.index
        return line

    def repeat(self, line: Line) -> None:
        """Say a line again that the robot could not finish."""
        self.question_text = None
        self._queue.appendleft(line)


@dataclass
class _Speech:
    command_id: str
    line: Line | None    # None for an adaptive intervention
    sent_at: float
    started: bool = False


class RobotLink:
    """Is the robot free to speak?

    robot/status alone is not enough: between sending a command and the robot's "speaking" it still
    says "idle". So the robot counts as busy from the moment a command is sent until it reports idle.
    """

    def __init__(self) -> None:
        self.state = "offline"
        self._speech: _Speech | None = None

    @property
    def ready(self) -> bool:
        return self.state == "idle" and self._speech is None

    def sent(self, command_id: str, line: Line | None, now: float) -> None:
        self._speech = _Speech(command_id, line, now)

    def forget_speech(self) -> None:
        self._speech = None

    def on_status(self, state: str, last_command_id: str | None) -> Line | None:
        """Update from robot/status. Returns the line that was cut off if the robot went offline."""
        self.state = state
        speech = self._speech
        if speech is None:
            return None
        if state == "offline":
            self._speech = None
            return speech.line
        if state in ("speaking", "moving"):
            speech.started = True
        elif speech.started or last_command_id == speech.command_id:
            self._speech = None
        return None

    def timed_out(self, now: float) -> str | None:
        """Give up on a command without an answer; returns its id so the engine can log it."""
        speech = self._speech
        if speech is None:
            return None
        limit = SPEECH_TIMEOUT_SEC if speech.started else ACK_TIMEOUT_SEC
        if now - speech.sent_at < limit:
            return None
        self._speech = None
        return speech.command_id


def main() -> None:
    types = sys.argv[1:] or sorted(p.stem for p in QUESTIONS_DIR.glob("*.json"))
    for interview_type in types:
        try:
            script = load_script(interview_type)
        except ValueError as e:
            raise SystemExit(f"[ERROR] {e}")
        print(f"[OK] {interview_type}: intro, {len(script.questions)} questions, closing")
        for i, question in enumerate(script.questions, 1):
            print(f"  {i}. {question}")


if __name__ == "__main__":
    main()
