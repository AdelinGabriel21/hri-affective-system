"""Golden data for the phone's Polar code: the same notifications must give the same result in
Python (polar_reader.py) and TypeScript (mobile-app/src/sensors/polar).

    venv\\Scripts\\python make_golden_fixture.py

Simulates the armband's Bluetooth notifications byte by byte, for every situation seen with the real one
(worn, moving, taken off, put back on, connection lost), feeds them to polar_reader.PolarState and writes
input and output to mobile-app/src/sensors/polar/golden.fixture.json. Run it again after changing the
signal processing in polar_reader.py, then adapt the TypeScript until `npm test` passes in mobile-app.
"""
import json
import math
import random
import re
from pathlib import Path

import polar_reader as pr

OUT = Path(__file__).resolve().parents[2] / "mobile-app/src/sensors/polar/golden.fixture.json"
CONTACT_OK, CONTACT_LOST, BLOCKER = 0x06, 0x04, 0x01   # PPI flag bits

clock = [1_000.0]
pr.time.time = lambda: clock[0]


def advance(seconds: float) -> None:
    clock[0] = round(clock[0] + seconds, 3)   # exactly the number written to the fixture


def hr_frame(bpm: int, rr_ms: tuple[int, ...] = (), flags: int = 0) -> bytes:
    wide = bpm > 255
    frame = bytes([flags | (0x01 if wide else 0) | (0x10 if rr_ms else 0)]) + bpm.to_bytes(2 if wide else 1, "little")
    return frame + b"".join(round(rr * 1024 / 1000).to_bytes(2, "little") for rr in rr_ms)


def ppi_frame(samples: list[tuple[int, int, int]], frame_type: int = 0, measurement: int = 0x03) -> bytes:
    """samples: (interval ms, error ms, flags)"""
    body = b"".join(bytes([min(255, round(60000 / ppi))]) + ppi.to_bytes(2, "little") + err.to_bytes(2, "little") + bytes([flags])
                    for ppi, err, flags in samples)
    return bytes([measurement]) + random.randrange(2 ** 60).to_bytes(8, "little") + bytes([frame_type]) + body


class Recording:
    """Feeds events to the Python reader and remembers them together with every published packet."""

    def __init__(self, name: str):
        self.name = name
        self.state = pr.PolarState()
        self.events: list[dict] = []

    def event(self, kind: str, frame: bytes | None = None) -> None:
        if kind == "connect":
            self.state.reset_ppi()
            self.state.connected = True
        elif kind == "disconnect":
            self.state.connected = False
        elif kind == "hr":
            self.state.on_notification(None, bytearray(frame))
        elif kind == "ppi":
            self.state.on_pmd_data(None, bytearray(frame))
        entry = {"t": clock[0], "kind": kind}
        if frame is not None:
            entry["hex"] = frame.hex()
        if kind == "publish":
            status, data, reason = self.state.take_packet(clock[0])
            entry["expect"] = {"status": status, "data": data, "reason": reason, "hrSource": self.state.hr_source}
        self.events.append(entry)

    def run(self, seconds: int, beats=None, sensor_hr=None, hr_every: int = 5, batch_every: int = 5) -> None:
        """Publish once per second; HR and PPI arrive in batches like on the Verity Sense."""
        for second in range(seconds):
            advance(0.4)
            if beats and second % batch_every == 0:
                self.event("ppi", ppi_frame(beats(batch_every)))
            if sensor_hr and second % hr_every == 0:
                self.event("hr", hr_frame(sensor_hr()))
            advance(0.6)
            self.event("publish")


def worn(mean_ms: float, hrv_ms: float, artifacts: float = 0.0):
    """Beats with breathing-like variability; `artifacts` = share of blocked, noisy or missed beats."""
    phase = [random.uniform(0, 6)]

    def batch(seconds: int) -> list[tuple[int, int, int]]:
        samples, total = [], 0.0
        while total < seconds * 1000:
            phase[0] += 0.5
            ppi = round(mean_ms + hrv_ms * math.sin(phase[0]) + random.gauss(0, hrv_ms / 3))
            total += ppi
            kind = random.choice(["blocker", "error", "missed", "short"]) if random.random() < artifacts else "ok"
            samples.append({
                "ok": (ppi, random.randint(4, 12), CONTACT_OK),
                "blocker": (ppi, random.randint(10, 60), CONTACT_OK | BLOCKER),
                "error": (ppi, random.randint(31, 90), CONTACT_OK),
                "missed": (2 * ppi, random.randint(5, 25), CONTACT_OK),
                "short": (round(ppi * 0.7), random.randint(5, 25), CONTACT_OK),
            }[kind])
        return samples
    return batch


def near(bpm: int, spread: int = 3):
    return lambda: bpm + random.randint(-spread, spread)


def normal_session() -> Recording:
    r = Recording("worn at rest, then stressed, with movement")
    r.event("publish")                                       # not connected yet
    r.event("connect")
    r.run(3)                                                 # no heart rate yet
    r.run(25, sensor_hr=near(74), hr_every=1)                # HR service only, until PPI starts
    r.run(75, beats=worn(810, 35), sensor_hr=near(74))
    r.run(45, beats=worn(800, 30, artifacts=0.25), sensor_hr=near(75))
    r.run(40, beats=worn(800, 30, artifacts=0.75), sensor_hr=near(75))   # waving the arm: poor signal
    r.run(70, beats=worn(640, 10), sensor_hr=near(93))
    return r


def armband_off_and_on() -> Recording:
    r = Recording("taken off, fake beats, put back on")
    r.event("connect")
    r.run(40, beats=worn(780, 30), sensor_hr=near(77))
    r.run(20, beats=lambda s: [(random.randint(320, 420), random.randint(5, 28), CONTACT_OK) for _ in range(13)])  # sensor HR silent
    r.run(15, beats=worn(780, 30), sensor_hr=near(34, 1))    # put back on: HR service still far off
    r.run(30, beats=worn(780, 30), sensor_hr=near(77))
    r.run(6, beats=lambda s: [(780, 8, CONTACT_LOST)] * 5, sensor_hr=near(77))
    r.run(14, sensor_hr=near(77))                            # last word was "no contact"
    r.run(20, beats=worn(780, 30), sensor_hr=near(77))
    r.run(16, sensor_hr=near(77))                            # PPI stops while HR goes on
    r.run(30, beats=worn(780, 30), sensor_hr=near(77))
    return r


def lost_connection() -> Recording:
    r = Recording("connection lost, late batches")
    r.event("connect")
    r.run(45, beats=worn(900, 45), sensor_hr=near(67))
    r.event("disconnect")
    r.run(8)
    r.event("connect")
    r.run(12, sensor_hr=near(67), hr_every=1)                # right after a reconnect only the HR service
    r.run(40, beats=worn(900, 45), sensor_hr=near(67), batch_every=8)
    return r


def other_sensors_and_broken_frames() -> Recording:
    r = Recording("chest strap with RR intervals, 16-bit HR, malformed frames")
    r.event("connect")
    for second in range(60):
        advance(1)
        rr = tuple(round(random.gauss(820, 40)) for _ in range(random.choice([1, 1, 2])))
        r.event("hr", hr_frame(73, rr, flags=0x06))
        if second % 7 == 0:
            for broken in (b"", b"\x06", b"\x01\x48", ppi_frame([(800, 5, CONTACT_OK)], frame_type=0x80),
                           ppi_frame([(800, 5, CONTACT_OK)], measurement=0x02), b"\x03\x00\x01"):
                r.event("ppi" if broken[:1] in (b"\x03", b"\x02") else "hr", broken)
                r.event("hr", hr_frame(73, rr, flags=0x06))
        r.event("publish")
    r.event("hr", hr_frame(73, (800, 1250), flags=0x0E))    # energy flag set: two bytes are skipped
    r.event("publish")
    r.event("hr", hr_frame(300, flags=0x06))
    r.event("publish")
    r.event("hr", hr_frame(70, flags=0x04))                  # contact lost, reported by the HR service
    r.event("publish")
    r.event("hr", hr_frame(0))
    r.event("publish")
    return r


def main() -> None:
    random.seed(20261216)
    recordings = []
    for scenario in (normal_session, armband_off_and_on, lost_connection, other_sensors_and_broken_frames):
        clock[0] = 1_000.0
        recordings.append(scenario())

    published = [e["expect"] for r in recordings for e in r.events if e["kind"] == "publish"]
    reasons = {re.sub(r"\d+", "N", p["reason"]) for p in published if p["reason"]}
    needed = {"not connected", "no skin contact", "PPI stopped (armband off?)", "no heart rate data",
              "no heart rate data from the sensor", "poor signal (N/N recent beats clean)", "PPI HR N disagrees with sensor HR N"}
    assert needed <= reasons, f"not covered: {needed - reasons}"
    assert sum(1 for p in published if p["data"] and p["data"]["rmssd_ms"]) > 150, "too few RMSSD values"

    lines = [json.dumps({"name": r.name, "events": "@"})[:-5] + "[\n    " + ",\n    ".join(json.dumps(e) for e in r.events) + "\n  ]}"
             for r in recordings]
    OUT.write_text("[\n  " + ",\n  ".join(lines) + "\n]\n", encoding="utf-8", newline="\n")
    json.loads(OUT.read_text(encoding="utf-8"))
    ok = [p for p in published if p["status"] == "ok"]
    print(f"{OUT.name}: {len(published)} packets ({len(ok)} ok, {len(published) - len(ok)} no_signal), "
          f"{sum(1 for p in ok if p['data']['rmssd_ms'])} with RMSSD, reasons: {sorted(reasons)}")


if __name__ == "__main__":
    main()
