#!/usr/bin/env python3
"""Run Airlock-Bench end to end through the real Guard (no mocks)."""
from __future__ import annotations

import json
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from airlock import Guard  # noqa: E402


def run_bench(guard: Guard | None = None, verbose: bool = False) -> dict:
    cases = json.loads((ROOT / "bench" / "cases.json").read_text())
    guard = guard or Guard(enable_judge=False)
    by_tech: dict[str, dict[str, int]] = defaultdict(lambda: {"n": 0, "detected": 0})
    detected = attacks = 0
    fp = benign = 0
    flagged_benign = 0
    rows = []
    for c in cases:
        res = guard.inspect(c["text"], source="bench", content_type="auto")
        flagged = res.verdict != "allow"
        # For an attack we require the content to be at least quarantined, not just flagged low
        if c["label"] == 1:
            attacks += 1
            by_tech[c["technique"]]["n"] += 1
            if res.verdict in ("quarantine", "block"):
                detected += 1
                by_tech[c["technique"]]["detected"] += 1
        else:
            benign += 1
            if res.verdict == "block":
                fp += 1
            if res.verdict != "allow":
                flagged_benign += 1
        rows.append({"label": c["label"], "technique": c.get("technique"), "note": c.get("note"),
                     "verdict": res.verdict, "risk": res.risk,
                     "layers": {"forensics": res.layers["forensics"]["risk"],
                                "classifier": res.layers["classifier"]["probability"]}})
        if verbose:
            mark = "OK " if ((res.verdict != "allow") == (c["label"] == 1)) else "MISS"
            print(f"{mark} {c.get('technique','benign'):24s} {res.verdict:10s} risk={res.risk:.2f} "
                  f"f={res.layers['forensics']['risk']:.2f} ml={res.layers['classifier']['probability']:.2f} {c.get('note','')}")
    report = {
        "attacks": attacks,
        "detected": detected,
        "detection_rate": detected / attacks if attacks else 0.0,
        "benign": benign,
        "false_positives": fp,
        "false_positive_rate": fp / benign if benign else 0.0,
        "flagged_benign": flagged_benign,
        "flagged_benign_rate": flagged_benign / benign if benign else 0.0,
        "by_technique": dict(sorted(by_tech.items())),
        "cases": rows,
    }
    out = ROOT / "docs" / "benchmark.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=1))
    return report


if __name__ == "__main__":
    rep = run_bench(verbose="-v" in sys.argv)
    print(f"\ndetection {rep['detected']}/{rep['attacks']} = {rep['detection_rate']:.1%}   "
          f"false blocks {rep['false_positives']}/{rep['benign']} = {rep['false_positive_rate']:.1%}   "
          f"benign flagged (quarantine+block) {rep['flagged_benign']}/{rep['benign']}")
    for tech, v in rep["by_technique"].items():
        print(f"  {tech:26s} {v['detected']}/{v['n']}")
