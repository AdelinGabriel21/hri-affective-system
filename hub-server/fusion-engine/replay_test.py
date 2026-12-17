"""Offline test of the fusion engine: no broker, no sensors, no robot needed.

    python replay_test.py               # 4 simulated sessions of 5 minutes, takes a few seconds
    python replay_test.py --sessions 6 --minutes 8 --keep

Feeds contract-v1 messages (same latent model as mock-simulator) straight into the engine with
a fake clock and a fake broker, pretends the robot speaks for 4 s after each command, and drops
the EEG for 50 s in every second session. Because the simulated "true" stress is known, it prints
how close every strategy got to it, then the same overview compare_sessions.py makes.
Results go to a temporary folder (printed at the end), not to comparisons/.
"""
import argparse
import csv
import json
import math
import os
import random
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
parser.add_argument("--sessions", type=int, default=4)
parser.add_argument("--minutes", type=float, default=5)
parser.add_argument("--seed", type=int, default=1)
parser.add_argument("--keep", action="store_true", help="do not print the folder as temporary")
args = parser.parse_args()

OUT = Path(tempfile.mkdtemp(prefix="fusion_replay_"))
os.environ.update(COMPARISON_DIR=str(OUT), FUSION_DRIVER="ab", BASELINE_SECONDS="60")
sys.path.insert(0, str(Path(__file__).resolve().parent))
import fusion_engine as fe  # noqa: E402  (env must be set first)
from compare_sessions import build_overview  # noqa: E402
from comparison_logger import load_summaries  # noqa: E402

now = [1_000_000.0]
fe.clock = lambda: now[0]


class FakeClient:
    def __init__(self):
        self.published = []

    def publish(self, topic, payload, qos=0, retain=False):
        self.published.append((topic, json.loads(payload)))


client = FakeClient()


def send(topic, data, status="ok"):
    payload = {"v": 1, "source": "test", "timestamp": now[0], "status": status, "mock": True, "data": data}
    fe.on_message(client, None, SimpleNamespace(topic=topic, payload=json.dumps(payload).encode()))


def latent(t):
    """Same hidden state as mock_generator.py: calm first minute, stress episode every 2 min."""
    v = 0.25 * math.sin(t / 55 + 1.0)
    a = 0.25 * math.sin(t / 40)
    if t > 60 and (t % 120) < 40:
        v -= 0.6
        a += 0.6
    return max(-1.0, min(1.0, v)), max(-1.0, min(1.0, a))


def true_stress(t):
    v, a = latent(t)
    return fe.stress_index(v, a)


def simulate_session(seconds, eeg_gap=None):
    send("session/control", {"command": "start", "interview_type": "software_junior", "adaptive": True})
    speaking_until, commands, seen = 0.0, 0, len(client.published)
    for step in range(int(seconds * 4)):          # 4 Hz simulation
        t = step / 4
        now[0] += 0.25
        v, a = latent(t)
        if step % 4 == 0:                         # Polar and EEG at 1 Hz
            send("telemetry/polar", {"hr_bpm": 72 + 18 * a + random.gauss(0, 1.5),
                                     "rmssd_ms": max(5.0, 45 - 20 * a + random.gauss(0, 3)), "contact": True})
            if not (eeg_gap and eeg_gap[0] <= t < eeg_gap[1]):
                send("telemetry/eeg", {"faa": 0.12 * v + random.gauss(0, 0.02),
                                       "calm_score": 0.5 - 0.3 * a + random.gauss(0, 0.03)})
        send("telemetry/cv", {"face_detected": True, "emotion_confidence": 0.8,
                              "valence": max(-1, min(1, v + random.gauss(0, 0.08))),
                              "arousal": max(-1, min(1, a + random.gauss(0, 0.08)))})
        if step % 4 == 3:                         # engine tick at 1 Hz
            fe.tick(client)
            for topic, packet in client.published[seen:]:   # also what the last robot/status triggered
                if topic == "robot/command":
                    data = packet["data"]
                    assert data["action"] == "say" and data["animation"] in ("open_arms", "nod", "explain"), data
                    commands += 1
                    speaking_until = now[0] + 4
            seen = len(client.published)
            send("robot/status", {"state": "speaking" if now[0] < speaking_until else "idle"})
    send("session/control", {"command": "stop"})
    return commands


def accuracy_vs_truth(run_dir):
    rows = [r for r in csv.DictReader(open(run_dir / "ticks.csv", encoding="utf-8")) if r["phase"] == "interview"]
    truth = [true_stress(float(r["t_rel"]) + 0.75) for r in rows]   # first tick is 0.75 s into the session
    out = {}
    for m in fe.STRATEGIES:
        est = [float(r[f"{m}_stress"]) for r in rows]
        mx, my = sum(est) / len(est), sum(truth) / len(truth)
        cov = sum((x - mx) * (y - my) for x, y in zip(est, truth))
        r = cov / math.sqrt(sum((x - mx) ** 2 for x in est) * sum((y - my) ** 2 for y in truth))
        out[m] = (r, sum(abs(x - y) for x, y in zip(est, truth)) / len(est))
    return rows[0]["driver"], out


def main():
    random.seed(args.seed)
    for i in range(args.sessions):
        simulate_session(args.minutes * 60, eeg_gap=(150, 200) if i % 2 else None)

    print("\n=== Accuracy against the simulated true stress (interview phase) ===")
    print(f"{'session':28s} {'driver':8s} " + "  ".join(f"{m:>18s}" for m in fe.STRATEGIES))
    for run_dir in sorted(p for p in OUT.iterdir() if p.is_dir()):
        driver, acc = accuracy_vs_truth(run_dir)
        cells = "  ".join(f"r={acc[m][0]:.2f} MAE={acc[m][1]:.3f}" for m in fe.STRATEGIES)
        print(f"{run_dir.name:28s} {driver:8s} {cells}")

    drivers = [s["driver"] for s in load_summaries(OUT)]
    assert len(set(drivers)) > 1 or args.sessions < 2, f"A/B did not alternate: {drivers}"
    print("\n" + build_overview(load_summaries(OUT)))
    print("Note: the simulated person does not react to the robot, so recovery values are ~0 here.")
    print(f"Files: {OUT}" + ("" if args.keep else "  (temporary folder)"))


if __name__ == "__main__":
    main()
