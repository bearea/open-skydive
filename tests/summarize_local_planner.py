"""Aggregate benchmark JSONL and stderr logs without storing any application names."""
import json
import sys
from collections import Counter
from pathlib import Path


def summarize(rows):
    counts = Counter(row[1] for row in rows)
    times = sorted(row[2] for row in rows)
    errors = Counter()
    for _, status, _, _, _, expected, actual in rows:
        if status != "wrong":
            continue
        if not expected:
            errors["false_positive"] += 1
        elif len(actual) != len(expected):
            errors["length"] += 1
        elif Counter(actual) == Counter(expected) and actual != expected:
            errors["order"] += 1
        elif actual == expected:
            errors["incomplete_status"] += 1
        else:
            errors["command_or_target"] += 1
    return dict(tasks=len(rows), correct=counts["ok"], accuracy=round(100 * counts["ok"]/len(rows), 2),
                abstained=counts["skip"], wrong=counts["wrong"], errors=errors,
                planner=sum(row[3] == "qwen" for row in rows),
                **{f"p{p}_ms": times[len(times)*p//100] for p in (50, 95, 99)})


def report(path):
    rows = list(map(json.loads, path.read_text().splitlines()))
    groups = {"all": rows, "single": [r for r in rows if r[0] in ("known", "miss")],
              "multi": [r for r in rows if r[0].isdigit()],
              "planner": [r for r in rows if r[3] == "qwen"]}
    for row in rows:
        groups.setdefault(row[0], []).append(row)
    log = Path(str(path) + ".log").read_text().splitlines()
    wall, cpu, rss, active, peak, cache = map(float, log[-1].split()[6:12])
    calls, median, p95 = map(float, log[-1].split()[-3:])
    assert len(groups["planner"]) == calls
    return dict(groups={key: summarize(value) for key, value in groups.items()},
                init_s=float(log[0].split()[1]), wall_s=wall, cpu_s=cpu,
                peak_rss_MiB=rss/2**20, mlx_active_MiB=active/2**20, mlx_peak_MiB=peak/2**20,
                mlx_cache_MiB=cache/2**20, inference_p50_ms=median, inference_p95_ms=p95)


if __name__ == "__main__":
    print(json.dumps({Path(p).name: report(Path(p)) for p in sys.argv[1:]}, indent=2))
