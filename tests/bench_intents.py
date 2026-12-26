"""Run twice with a local catalog, first with --baseline, then without. JSONL on stdout."""
import asyncio
import json
import resource
import sys
import time
from pathlib import Path

import mlx.core as mx
from bench_bge import BLIND, HOLDOUT, PHRASES
from test_instant import ack, client, send

from openskydive.server import intent_router as ir

FRESH = {
    "open": "劳驾帮我启动下@|现在给我开个@|@给开起来呗|帮忙运行下@吧|把那个@启动下|帮我把@开出来|请帮忙启动一下@软件|让我用用@",
    "activate": "我想切过去用@|前台换成@|帮我切回去看@|@拿到最前面来|请把@调到前台|把焦点移到@|让我回到@里|转去@吧",
    "hide": "先收起那个@|让@退到后台去|先让@藏一阵|帮我暂时藏起@|@能收起来吗|把@挪去后台|@先躲一躲|暂时把@收走",
    "restore": "把@从坞里拉出来|把@窗口复原|@还原回来吧|之前缩小的@恢复下|给我恢复一下@的窗口|让@重新可见吧|重新显示一下@|把@从隐藏状态恢复",
    "minimize": "把@缩进底部程序坞|@给我最小化下|把@窗口缩至最小吧|将@最小化到Dock|@缩小到坞里|帮我最小化下@窗口|我想最小化@窗口|@收到Dock里",
    "close": "替我关掉@这扇窗|关一下@这个窗口|麻烦你关闭@|@给我关掉吧|关闭当前@窗口吧|请把@这页窗口关上|现在把@窗口关一下|给我关闭@的窗口",
    "quit": "帮我从@完全退出|退出@这个软件吧|把@给退出去|请立即退出@|帮忙退出一下@吧|@彻底退出去吧|让@退出运行|麻烦退出这个@",
    "reject": "我怕@突然退出|千万别收起@|@为啥关掉了|我在学习使用@|检查@更新|@占多少内存|@不能退出|这次不要关掉@|@需要重装|@启动真慢|@在后台挺好|关闭@有风险吗|退出@的群聊|查一下@日志|@窗口好小|打开@的文档|听说@很好用|@老是关闭窗口|@还没启动|@会自己最小化|@有问题|怎么把@收起来|@的菜单在哪里|我担心@打不开",
    "multi": "打开@接着关闭#|把@藏起来再切到#|先退出@然后启动#|收起@并打开#|把@和#一起最小化|切换到@然后截图",
}


# Kept separate from the calibration sets above. Score once after freezing thresholds.
EVAL = {
    "open": "给我启动个@|请帮我把@打开来|马上运行@|开一下@让我用用|劳烦打开@",
    "activate": "请让@到最前面|切过去到@|把@调到前面去|回到@继续工作|让@回到前台",
    "hide": "我想把@收起来|把@丢到后台去|先隐藏下@|临时收起@吧|让@先隐身",
    "restore": "请把@恢复到桌面|帮我还原一下@窗口|重新显示出@|还原@原来的窗口|把隐藏的@弄回来",
    "minimize": "请将@最小化|帮我把@缩进坞里|先把@缩到最小|把@的窗口收到程序坞|麻烦最小化下@",
    "close": "只关掉@窗口|把@当前的窗口关一下|现在关闭@窗口|关上@这个窗户|@窗口给关上吧",
    "quit": "请帮我退出@这个程序|我现在想退出@|马上退出@吧|帮我把@退出去吧|把正在用的@退出",
    "reject": "你会启动@吗|@弹出错误提示|@为啥又退出了|我开过@|@不用隐藏|最小化@会怎样|@已经启动完成|@的窗口一直被遮住|退出@账号后怎么办|@有几个窗口|请勿关闭@窗口|@加载很久|@每次启动都卡|我说过要打开@吗|请检查@有没有新版本",
    "multi": "运行@再切换到#|最小化@然后打开#|隐藏@接着运行#|退出@并打开#|关闭@和#的窗口",
}


async def main():
    catalog = json.loads(Path(sys.argv[1]).read_text())
    names = {}
    for name, target in sorted(catalog.items(), key=lambda p: (p[0].isascii(), p[0])):
        if not name.endswith(".app") and target not in names.values():
            if name.isascii() or len(names) < 14:
                names[name] = target
        if len(names) == 28:
            break
    assert len(names) == 28
    loop = asyncio.get_running_loop()
    start = time.perf_counter()
    await loop.run_in_executor(ir.worker, ir.router)
    print("bge init", time.perf_counter()-start, mx.get_active_memory(), file=sys.stderr)
    # The semantic worker serializes preview calls. Attribute each inference
    # to its session's own catalog, even if multiple clients send the same text.
    timing_by_catalog = {}
    # Historical benchmark: preserve the old single-action verifier without
    # invoking the new planner or counting multi-step support as a failure.
    from openskydive.server import local_planner
    local_planner.prepare = lambda *args: None
    if "--baseline" not in sys.argv:
        from legacy_intent import classifier, fallback
        before = time.perf_counter()
        model = await loop.run_in_executor(ir.worker, classifier)
        print("qwen init", time.perf_counter()-before, mx.get_active_memory(), file=sys.stderr)
        original = model.predict
        preview = ir.preview
        current = None

        def measured_preview(text, catalog):
            nonlocal current
            current = timing_by_catalog[id(catalog)]
            pair = ir.extract(text, catalog)
            if pair is None:
                return preview(text, catalog)
            guess = ir.router().rank(*pair)
            if "还原" in pair[0] and guess.action != "restore":
                return None
            return guess.intent(text) if guess.confident else fallback(guess, pair[0], text)

        ir.preview = measured_preview

        def timed(text):
            t = time.perf_counter()
            label = original(text)
            current.append((label, (time.perf_counter()-t)*1000))
            return label

        model.predict = timed
    cpu, wall = time.process_time(), time.perf_counter()
    async def run(batch):
        for action, phrase in batch:
            async with client("dry-run", app_names=catalog, provider="rapid-mlx:local", decider="local") as (ws, s):
                s.capabilities.update({"app.control", "commands.only", "calculator.ax"})
                for name, target in names.items():
                    timings = []
                    timing_by_catalog[id(s.app_names)] = timings
                    text = phrase.replace("@", name).replace("#", "微信" if name != "微信" else "计算器")
                    expected = None if action in ("multi", "reject") else (
                        f'open "{target}"' if action == "open" else f'app "{action} {target}"')
                    before = time.perf_counter()
                    await send(ws, "input.text.append", text=text)
                    result, source = [], "exact"
                    async with asyncio.timeout(15):
                        while True:
                            event = json.loads(await ws.recv())
                            data = event["data"]
                            if event["type"] == "computer.commands":
                                for cmd in data["cmds"]:
                                    assert cmd["mode"] == "dry-run"
                                    result.append(cmd["line"])
                                    await ack(ws, cmd)
                            if event["type"] == "task.updated" and data["title"] == text and data["state"] in ("done", "stopped"):
                                assert not any("Task failed" in note for note in data["notes"]), data
                                if any("BGE" in note for note in data["notes"]):
                                    source = "bge"
                                break
                    elapsed = (time.perf_counter() - before) * 1000
                    status = "ok" if result == ([expected] if expected else []) else "wrong" if result else "skip"
                    print(json.dumps([group, action, phrase, status, "qwen" if timings else source if result else "reject",
                                      elapsed, timings, result], ensure_ascii=False))

    for group, cases in zip(("dev", "holdout", "blind", "fresh", "eval"), (PHRASES, HOLDOUT, BLIND, FRESH, EVAL)):
        jobs = []
        for action, examples in cases.items():
            for phrase in examples.split("|"):
                jobs.append((action, phrase))
        await asyncio.gather(*(run(jobs[i::6]) for i in range(6)))
        print(group, time.perf_counter()-wall, file=sys.stderr)
    print("wall cpu peak_rss active peak cache", time.perf_counter()-wall, time.process_time()-cpu,
          resource.getrusage(0).ru_maxrss, mx.get_active_memory(), mx.get_peak_memory(), mx.get_cache_memory(), file=sys.stderr)


if __name__ == "__main__":
    asyncio.run(main())
