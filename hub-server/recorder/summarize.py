"""Check a recorded session: duration, messages per topic and gaps in affect/state.

    python summarize.py                  list the latest sessions
    python summarize.py <session_id>
"""
import argparse
import sqlite3
from datetime import datetime

from store import DB_PATH

GAP_SECONDS = 2.0   # affect/state comes once per second, so a longer pause means lost data
EXPECTED_TOPICS = ("session/state", "session/control", "affect/state", "robot/command", "robot/status",
                   "telemetry/polar", "telemetry/eeg", "telemetry/cv")


def clock(timestamp: float) -> str:
    return f"{datetime.fromtimestamp(timestamp):%Y-%m-%d %H:%M:%S}"


def minutes(seconds: float) -> str:
    return f"{int(seconds) // 60}:{int(seconds) % 60:02d} min"


def find_gaps(times: list[float], limit: float = GAP_SECONDS) -> list[tuple[float, float]]:
    """(start, length) of every pause longer than `limit` between sorted timestamps."""
    return [(a, b - a) for a, b in zip(times, times[1:]) if b - a > limit]


def list_sessions(conn: sqlite3.Connection) -> None:
    rows = conn.execute("SELECT session_id, started_at, finished_at, adaptive FROM sessions ORDER BY started_at DESC LIMIT 10")
    for session_id, started, finished, adaptive in rows:
        duration = minutes(finished - started) if finished else "not finished"
        print(f"{session_id}  {'adaptive' if adaptive else 'non-adaptive':12s}  {clock(started)}  {duration}")


def summarize(conn: sqlite3.Connection, session_id: str) -> None:
    session = conn.execute("SELECT interview_type, adaptive, started_at, finished_at FROM sessions WHERE session_id = ?",
                           (session_id,)).fetchone()
    if session is None:
        raise SystemExit(f"No session {session_id!r} in {DB_PATH}. Run summarize.py without an id to list them.")
    interview_type, adaptive, started, finished = session

    counts = dict(conn.execute("SELECT topic, COUNT(*) FROM messages WHERE session_id = ? GROUP BY topic", (session_id,)))
    mocked = dict(conn.execute("SELECT topic, COUNT(*) FROM messages WHERE session_id = ? AND mock = 1 GROUP BY topic", (session_id,)))
    last = conn.execute("SELECT MAX(received_at) FROM messages WHERE session_id = ?", (session_id,)).fetchone()[0]
    end = finished or last or started

    print(f"Session    {session_id}")
    print(f"Interview  {interview_type}, {'adaptive' if adaptive else 'non-adaptive'}")
    print(f"Started    {clock(started)}")
    print(f"Finished   {clock(finished) if finished else 'NOT FINISHED, last message ' + clock(end)}")
    print(f"Duration   {minutes(end - started)}")

    print("\nMessages per topic")
    for topic in [*EXPECTED_TOPICS, *sorted(set(counts) - set(EXPECTED_TOPICS))]:
        count = counts.get(topic, 0)
        note = "  <- none recorded" if count == 0 else f"  ({mocked[topic]} simulated)" if topic in mocked else ""
        print(f"  {topic:26s}{count:6d}{note}")

    times = [t for (t,) in conn.execute(
        "SELECT received_at FROM messages WHERE session_id = ? AND topic = 'affect/state' ORDER BY received_at", (session_id,))]
    gaps = find_gaps([started, *times, end])  # start and end included, so a missing beginning shows up too
    print(f"\nGaps over {GAP_SECONDS:.0f} s in affect/state: {len(gaps) or 'none'}")
    for start, length in gaps:
        print(f"  {length:6.1f} s, {minutes(start - started)} after the start ({clock(start)})")


def main() -> None:
    parser = argparse.ArgumentParser(description="Check a recorded session.")
    parser.add_argument("session_id", nargs="?", help="leave out to list the latest sessions")
    args = parser.parse_args()
    if not DB_PATH.exists():
        raise SystemExit(f"No database at {DB_PATH}. Is RECORDER_DB in .env right, and did the recorder run?")
    conn = sqlite3.connect(DB_PATH)
    conn.execute("PRAGMA query_only=ON")
    if args.session_id:
        summarize(conn, args.session_id)
    else:
        list_sessions(conn)


if __name__ == "__main__":
    main()
