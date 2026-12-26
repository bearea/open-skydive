"""Offline benchmark. Arguments: catalog.json, previous bench_intents JSONL. No result cache."""
import asyncio
import json
import os
import random
import resource
import sys
import time
from collections import Counter
from pathlib import Path

import mlx.core as mx
from test_instant import ack, client, send

from openskydive.server.intent_router import router, worker
from openskydive.server.local_planner import planner

WORDS = {
    "open": ["打开@", "启动@", "请运行@", "把@打开"],
    "hide": ["隐藏@", "收起@", "把@藏起来", "把@放到后台"],
    "activate": ["切到@", "切换到@", "回到@", "把@调到前台"],
    "minimize": ["最小化@", "将@最小化", "把@缩到程序坞", "把@缩到最小"],
    "restore": ["恢复@", "还原@", "取消隐藏@", "让@重新显示"],
    "close": ["关闭@", "关掉@", "把@关上", "关闭@窗口"],
    "quit": ["退出@", "彻底退出@", "退出@程序", "把@退出去"],
}


def line(action, target):
    return f'open "{target}"' if action == "open" else f'app "{action} {target}"'


def cases(catalog, previous):
    names = {}
    for name, target in sorted(catalog.items(), key=lambda p: (p[0].isascii(), p[0])):
        if not name.endswith(".app") and target not in names.values():
            if name.isascii() or len(names) < 14:
                names[name] = target
        if len(names) == 28:
            break
    items = list(names.items())
    counts = Counter()
    for group, action, phrase, status, _, _, _, result in previous:
        key = group, action, phrase
        name, target = items[counts[key] % 28]
        counts[key] += 1
        if action == 'multi':
            continue
        text = phrase.replace("@", name).replace("#", "微信" if name != "微信" else "计算器")
        expected = [] if action == "reject" else [line(action, target)]
        if status == "ok":
            assert result == expected
        yield ("negative" if not expected else "miss" if status == "skip" else "known", text, expected)
    rng = random.Random(908)
    for n, size in [(2, 3200), (3, 1200), (4, 400)]:
        seen = set()
        while len(seen) < size:
            selected = rng.sample(items, n)
            actions = rng.sample(list(WORDS), n)
            text = rng.choice(["", "请", "先", "帮我先"])
            for i, ((name, _), action) in enumerate(zip(selected, actions)):
                if i:
                    text += rng.choice(["然后", "再", "，接着", "，最后" if i == n-1 else "，然后"])
                text += rng.choice(WORDS[action]).replace("@", name)
            if text not in seen:
                seen.add(text)
                yield str(n), text, [line(a, y) for a, (_, y) in zip(actions, selected)]


async def main():
    catalog = json.loads(Path(sys.argv[1]).read_text())
    if "--replay" in sys.argv:
        jobs = json.loads(Path(sys.argv[sys.argv.index("--replay") + 1]).read_text())
    else:
        jobs = list(cases(catalog, map(json.loads, Path(sys.argv[2]).read_text().splitlines())))
        rng = random.Random(9)
        if "--sample" in sys.argv:
            quotas = {"known": 1200, "miss": 240, "negative": 720, "2": 560, "3": 210, "4": 70}
            jobs = [job for group, n in quotas.items()
                    for job in rng.sample([job for job in jobs if job[0] == group], n)]
        rng.shuffle(jobs)
    provider = "rapid-mlx:local" if "--legacy" in sys.argv else "local-commands:qwen3-0.6b"
    # A simulated client acknowledges every line. No command goes to a Mac.
    mode = "background" if "--background" in sys.argv else "dry-run"
    loop = asyncio.get_running_loop()
    start = time.perf_counter()
    await loop.run_in_executor(worker, router)
    model = await loop.run_in_executor(worker, planner)
    print("init", time.perf_counter()-start, Counter(j[0] for j in jobs), file=sys.stderr)
    os.environ["OPENSKYDIVE_QWEN_PLANNING"] = "joint" if "--joint" in sys.argv else "segmented"
    original = model.plan
    durations = []

    def timed(*args):
        t = time.perf_counter()
        plan = original(*args)
        durations.append(1000 * (time.perf_counter()-t))
        return plan

    model.plan = timed
    start, cpu = time.perf_counter(), time.process_time()

    async def run(batch):
        size = 1 if "--replay" in sys.argv else 24
        for i in range(0, len(batch), size):
            async with client(mode, app_names=catalog, provider=provider, decider="local") as (ws, s):
                s.capabilities.update({"app.control", "commands.only", "calculator.ax"})
                for group, text, expected in batch[i:i+size]:
                    result = []
                    t = time.perf_counter()
                    await send(ws, "input.text.append", text=text)
                    async with asyncio.timeout(15):
                        while True:
                            event = json.loads(await ws.recv())
                            data = event["data"]
                            if event["type"] == "computer.commands":
                                for cmd in data["cmds"]:
                                    assert cmd["mode"] == mode
                                    if not cmd["line"].startswith("done "):
                                        result.append(cmd["line"])
                                    await ack(ws, cmd)
                            if event["type"] == "task.updated" and data["title"] == text and data["state"] in ("done", "stopped"):
                                assert not any("Task failed" in note for note in data["notes"]), data
                                source = "qwen" if any("Planner" in note for note in data["notes"]) else "fast"
                                break
                    status = ("ok" if result == expected and (not expected or data["state"] == "done")
                              else "skip" if not result else "wrong")
                    print(json.dumps([group, status, round(1000*(time.perf_counter()-t), 3),
                                      source, text, expected, result], ensure_ascii=False))

    await asyncio.gather(*(run(jobs[i::6]) for i in range(6)))
    durations.sort()
    print("wall cpu rss active peak cache", time.perf_counter()-start, time.process_time()-cpu,
          resource.getrusage(0).ru_maxrss, mx.get_active_memory(), mx.get_peak_memory(), mx.get_cache_memory(),
          "calls p50 p95", len(durations), durations[len(durations)//2] if durations else None,
          durations[int(len(durations)*.95)] if durations else None, file=sys.stderr)


if __name__ == "__main__":
    asyncio.run(main())
