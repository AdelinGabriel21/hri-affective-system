"""Aggregate every stored comparison into one overview for the report / presentation.

    python compare_sessions.py                 # sessions only
    python compare_sessions.py --include-demo  # also runs without a session
    python compare_sessions.py --dir path/to/comparisons

Prints Markdown tables and writes them to <dir>/overview.md.

Table 1 (shadow comparison): all strategies saw exactly the same input in every run, so their
outputs can be compared directly. Table 2: how similar the strategies' outputs were.
Table 3 (A/B): which strategy actually drove the robot, and how the participant recovered
after its interventions. Heart-rate change is the fairest measure there, because it does not
depend on any fusion method.
"""
import argparse
import os
from pathlib import Path

from comparison_logger import load_summaries

DEFAULT_DIR = Path(os.getenv("COMPARISON_DIR") or Path(__file__).resolve().parent / "comparisons")


def mean(xs):
    xs = [x for x in xs if x is not None]
    return sum(xs) / len(xs) if xs else None


def fmt(x, digits=3):
    return "–" if x is None else f"{x:.{digits}f}"


def table(header, rows):
    lines = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    lines += ["| " + " | ".join(str(c) for c in row) + " |" for row in rows]
    return "\n".join(lines)


def build_overview(summaries):
    methods = sorted({m for s in summaries for m in s.get("methods", {})})
    minutes = sum(s.get("analyzed_minutes", 0) for s in summaries)
    out = [f"# Fusion strategy comparison\n\n{len(summaries)} runs, {minutes:.1f} analyzed minutes "
           f"(interview phase).\n"]

    rows = []
    for m in methods:
        stats = [s["methods"][m] for s in summaries if m in s.get("methods", {})]
        per_10min = mean([st["would_trigger"] / s["analyzed_minutes"] * 10
                          for s, st in zip(summaries, stats) if s.get("analyzed_minutes")])
        rows.append([
            m, len(stats),
            fmt(mean([st["mean_stress"] for st in stats])),
            fmt(mean([st["jitter"] for st in stats]), 4),
            fmt(mean([st["mood_switches_per_min"] for st in stats]), 2),
            fmt(mean([st["mood_share"].get("stressed", 0.0) for st in stats])),
            fmt(per_10min, 1),
        ])
    out.append("## 1. Shadow comparison (same input for every strategy)\n")
    out.append(table(["method", "runs", "mean stress", "jitter", "mood switches/min",
                      "share 'stressed'", "would react /10 min"], rows))

    pairs = sorted({p for s in summaries for p in s.get("pairwise", {})})
    rows = []
    for p in pairs:
        stats = [s["pairwise"][p] for s in summaries if p in s.get("pairwise", {})]
        rows.append([p.replace("_vs_", " vs "),
                     fmt(mean([st["mood_agreement"] for st in stats])),
                     fmt(mean([st["stress_correlation"] for st in stats])),
                     fmt(mean([st["stress_mean_abs_diff"] for st in stats]))])
    out.append("\n## 2. Agreement between strategies\n")
    out.append(table(["pair", "same mood (share of ticks)", "stress correlation", "mean |stress diff|"], rows))

    drivers = sorted({s.get("driver") for s in summaries})
    rows = []
    for d in drivers:
        runs = [s for s in summaries if s.get("driver") == d]
        ivs = [s.get("interventions", {}) for s in runs]
        count = sum(i.get("count", 0) for i in ivs)
        rows.append([
            d, len(runs), count,
            fmt(mean([i.get("mean_recovery", {}).get(d) for i in ivs])),
            fmt(mean([i.get("mean_hr_delta") for i in ivs]), 2),
        ])
    out.append("\n## 3. A/B: strategy driving the robot\n")
    out.append(table(["driver", "runs", "interventions", "mean stress recovery (own measure)",
                      "mean HR change after intervention (bpm)"], rows))
    out.append("\nRecovery = stress before − stress 12 s after the robot reacted (positive = calmer). "
               "A negative HR change means the heart rate went down.")
    return "\n".join(out) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dir", type=Path, default=DEFAULT_DIR)
    parser.add_argument("--include-demo", action="store_true", help="include runs without a session")
    args = parser.parse_args()

    summaries = [s for s in load_summaries(args.dir) if args.include_demo or s.get("kind") == "session"]
    if not summaries:
        raise SystemExit(f"No finished runs in {args.dir}" + ("" if args.include_demo else " (try --include-demo)"))
    overview = build_overview(summaries)
    print(overview)
    (args.dir / "overview.md").write_text(overview, encoding="utf-8")
    print(f"Written to {args.dir / 'overview.md'}")


if __name__ == "__main__":
    main()
