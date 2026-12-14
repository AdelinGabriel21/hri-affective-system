"""Stores the comparison of all fusion strategies, per run, for analysis and showcasing.

COMPARISON_DIR/<run_id>/
    meta.json           run info, which strategy drove the robot, strategy descriptions
    ticks.csv           one row per tick: sensor inputs + every strategy's output
    interventions.csv   robot reactions with stress before/after (all strategies) and heart rate
    summary.json        written when the run ends: per-strategy statistics, pairwise agreement

compare_sessions.py aggregates the summaries of all runs into one overview.
"""
import csv
import json
import math
from itertools import combinations
from pathlib import Path

INPUT_CHANNELS = ("cv_v", "cv_a", "eeg_v", "eeg_a", "polar_a")
METHOD_FIELDS = ("valence", "arousal", "stress", "mood", "confidence", "would_trigger")


def _fmt(value):
    if value is None:
        return ""
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, float):
        return round(value, 4)
    return value


def _mean(xs):
    return sum(xs) / len(xs) if xs else None


def _std(xs):
    m = _mean(xs)
    return math.sqrt(sum((x - m) ** 2 for x in xs) / len(xs)) if xs else None


def _pearson(xs, ys):
    if len(xs) < 3:
        return None
    mx, my = _mean(xs), _mean(ys)
    sx = math.sqrt(sum((x - mx) ** 2 for x in xs))
    sy = math.sqrt(sum((y - my) ** 2 for y in ys))
    if sx < 1e-9 or sy < 1e-9:
        return None
    return sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / (sx * sy)


def _round(x, n=3):
    return None if x is None else round(x, n)


class ComparisonLogger:
    def __init__(self, root, run_id, meta, strategies, tick_seconds=1.0):
        self.dir = Path(root) / run_id
        self.dir.mkdir(parents=True, exist_ok=True)
        self.methods = list(strategies)
        self.extras = {name: tuple(s.extra_fields) for name, s in strategies.items()}
        self.tick_seconds = tick_seconds
        self.meta = dict(meta, strategies={name: s.description for name, s in strategies.items()})
        self._write_json("meta.json", self.meta)

        columns = ["timestamp", "t_rel", "phase", "question_index", "driver",
                   "src_polar", "src_eeg", "src_cv", "hr_bpm"]
        columns += [f"in_{ch}" for ch in INPUT_CHANNELS]
        for m in self.methods:
            columns += [f"{m}_{f}" for f in METHOD_FIELDS + self.extras[m]]
        self._ticks_file = open(self.dir / "ticks.csv", "w", newline="", encoding="utf-8")
        self._ticks = csv.DictWriter(self._ticks_file, fieldnames=columns)
        self._ticks.writeheader()

        self._iv_file = None
        self._iv = None
        self.t0 = None
        self.rows = []            # compact copy for the summary
        self.interventions = []

    def _write_json(self, name, obj):
        with open(self.dir / name, "w", encoding="utf-8") as f:
            json.dump(obj, f, indent=2, ensure_ascii=False)

    def t_rel(self, now):
        return round(now - self.t0, 2) if self.t0 is not None else 0.0

    def log_tick(self, now, phase, question_index, driver, statuses, inputs, hr_bpm, results):
        if self.t0 is None:
            self.t0 = now
        row = {
            "timestamp": round(now, 3), "t_rel": self.t_rel(now), "phase": phase,
            "question_index": _fmt(question_index), "driver": driver,
            "src_polar": statuses.get("polar"), "src_eeg": statuses.get("eeg"),
            "src_cv": statuses.get("cv"), "hr_bpm": _fmt(hr_bpm),
        }
        for ch in INPUT_CHANNELS:
            r = inputs.get(ch)
            row[f"in_{ch}"] = _fmt(r.value) if r else ""
        for m in self.methods:
            for f in METHOD_FIELDS + self.extras[m]:
                row[f"{m}_{f}"] = _fmt(results[m].get(f))
        self._ticks.writerow(row)
        self._ticks_file.flush()
        self.rows.append({
            "phase": phase,
            "has_input": bool(inputs),
            **{m: (results[m]["stress"], results[m]["mood"], results[m]["would_trigger"]) for m in self.methods},
        })

    def log_intervention(self, row):
        if self._iv is None:
            self._iv_file = open(self.dir / "interventions.csv", "w", newline="", encoding="utf-8")
            self._iv = csv.DictWriter(self._iv_file, fieldnames=list(row))
            self._iv.writeheader()
        self._iv.writerow({k: _fmt(v) for k, v in row.items()})
        self._iv_file.flush()
        self.interventions.append(row)

    def close(self, end_meta=None):
        self._ticks_file.close()
        if self._iv_file:
            self._iv_file.close()
        summary = dict(self.meta, **(end_meta or {}))
        summary.pop("strategies", None)
        summary.update(self._summarize())
        self._write_json("summary.json", summary)
        return summary

    def _summarize(self):
        # Statistics over the interview phase with at least one sensor; fall back to everything
        ticks = [r for r in self.rows if r["phase"] == "interview" and r["has_input"]]
        if not ticks:
            ticks = [r for r in self.rows if r["has_input"]]
        minutes = len(ticks) * self.tick_seconds / 60.0

        methods = {}
        for m in self.methods:
            stress = [r[m][0] for r in ticks]
            moods = [r[m][1] for r in ticks]
            switches = sum(1 for a, b in zip(moods, moods[1:]) if a != b)
            methods[m] = {
                "mean_stress": _round(_mean(stress)),
                "std_stress": _round(_std(stress)),
                # mean absolute change per tick: how jumpy the output is
                "jitter": _round(_mean([abs(b - a) for a, b in zip(stress, stress[1:])]), 4),
                "mood_share": {mood: round(moods.count(mood) / len(moods), 3) for mood in sorted(set(moods))},
                "mood_switches_per_min": _round(switches / minutes, 2) if minutes else None,
                "would_trigger": sum(1 for r in ticks if r[m][2]),
            }

        pairwise = {}
        for a, b in combinations(self.methods, 2):
            sa = [r[a][0] for r in ticks]
            sb = [r[b][0] for r in ticks]
            pairwise[f"{a}_vs_{b}"] = {
                "mood_agreement": _round(_mean([1.0 if r[a][1] == r[b][1] else 0.0 for r in ticks])),
                "stress_correlation": _round(_pearson(sa, sb)),
                "stress_mean_abs_diff": _round(_mean([abs(x - y) for x, y in zip(sa, sb)])),
            }

        ivs = self.interventions
        interventions = {"count": len(ivs)}
        if ivs:
            interventions["by_intent"] = {i: sum(1 for r in ivs if r["intent"] == i) for i in sorted({r["intent"] for r in ivs})}
            # Recovery = stress before - stress after, measured by each strategy (positive = calmer)
            interventions["mean_recovery"] = {
                m: _round(_mean([r[f"recovery_{m}"] for r in ivs if r.get(f"recovery_{m}") is not None]))
                for m in self.methods
            }
            # Heart-rate change is independent of every fusion method: a neutral judge for A/B
            hr = [r["hr_delta"] for r in ivs if r.get("hr_delta") is not None]
            interventions["mean_hr_delta"] = _round(_mean(hr), 2)

        return {
            "n_ticks": len(self.rows),
            "analyzed_ticks": len(ticks),
            "analyzed_minutes": round(minutes, 2),
            "methods": methods,
            "pairwise": pairwise,
            "interventions": interventions,
        }


def load_summaries(root):
    summaries = []
    for path in sorted(Path(root).glob("*/summary.json")):
        try:
            with open(path, encoding="utf-8") as f:
                summaries.append(json.load(f))
        except (OSError, json.JSONDecodeError):
            continue
    return summaries


def completed_runs_by_driver(root, kind="session"):
    counts = {}
    for s in load_summaries(root):
        if s.get("kind") == kind:
            counts[s.get("driver")] = counts.get(s.get("driver"), 0) + 1
    return counts
