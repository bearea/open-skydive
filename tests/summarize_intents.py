"""Summarize bench_intents.py JSONL results without exposing installed app names."""
import json
import sys
from collections import Counter
from pathlib import Path


def latency(samples):
    ordered = sorted(samples)
    if not ordered:
        return {}
    return {f"p{p}_ms": round(ordered[int(len(ordered) * p / 100)], 2) for p in (50, 95, 99)}


def summary(rows):
    counts = Counter(("negative" if row[1] in {"reject", "multi"} else "command", row[3]) for row in rows)
    commands = sum(n for (key, _), n in counts.items() if key == "command")
    correct = counts["command", "ok"]
    return {
        "cases": len(rows),
        "distinct_templates": len({r[2] for r in rows}),
        "commands": commands,
        "command_correct": correct,
        "command_accuracy_pct": round(100 * correct / commands, 2) if commands else None,
        "command_abstained": counts["command", "skip"],
        "command_wrong": counts["command", "wrong"],
        "correct_rejections": counts["negative", "ok"],
        "false_positives": counts["negative", "wrong"],
        "overall_pct": round(100 * (correct + counts["negative", "ok"]) / len(rows), 2),
        "latency": latency([r[5] for r in rows]),
        "qwen_calls": sum(bool(r[6]) for r in rows),
        "qwen_inference": latency([r[6][0][1] for r in rows if r[6]]),
        "qwen_correct_commands": sum(bool(r[6] and r[7] and r[3] == "ok") for r in rows),
        "wrong_templates": dict(Counter(r[2] for r in rows if r[3] == "wrong")),
    }


def report(path):
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    groups = dict.fromkeys(row[0] for row in rows)
    return {"all": summary(rows), **{g: summary([r for r in rows if r[0] == g]) for g in groups}}


if __name__ == "__main__":
    print(json.dumps({Path(p).name: report(Path(p)) for p in sys.argv[1:]}, ensure_ascii=False, indent=2))
