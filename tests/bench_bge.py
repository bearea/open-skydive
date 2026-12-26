"""Offline dry-run benchmark: PYTHONPATH=tests .venv/bin/python tests/bench_bge.py [catalog.json]."""
import asyncio
import json
import resource
import statistics
import sys
import time
from collections import Counter
from pathlib import Path

from openskydive.server.intent_router import router, worker
from test_instant import ack, client, send

# Distinct sentence patterns; swapping the target tests entity resolution, not linguistic diversity.
PHRASES = {
    "open": "打开@|启动@|把@打开|帮我开个@吧|给我启动一下@呗|我想用@|把@运行起来吧|开一下@行不行|麻烦开个@|让我用一下@|帮我启动@这个软件|把@给我打开吧|开个@给我用用|请运行一下@|能打开@吗",
    "activate": "切换@|切换到@|激活@|调出@|把@切回来|带我回到@|请返回@|我想切回@|把@顶到前面|调一下@到前台|把@叫出来|回@去|让我回到@那边|请将@移至最前方|帮忙把@调到最上面",
    "hide": "隐藏@|收起@|把@收起来|@先放一边去|帮我把@暂时藏一藏|@先躲一躲|把@放一边儿|把@收到后台|@别挡着屏幕|先把@挪到后台去|让@暂时从桌面消失|麻烦藏一下@|把@先收了吧|暂时隐藏一下@吧|先把@搁一边",
    "minimize": "最小化@|把@最小化|缩小到程序坞@|把@缩回Dock|@窗口缩到最小|给我把@最小化一下|让@缩进程序坞|@缩到任务栏里去|@的窗口给我最小化|帮忙把@缩到最下面|缩小@到程序坞|把@最小化了吧|能最小化@吗|@放到程序坞里|@缩到dock栏",
    "restore": "恢复@|还原@|取消隐藏@|把@从最小化恢复过来|@重新显示一下|让@重新出现吧|@从程序坞里拉回来|恢复一下@的窗口|让@回到原来的大小|把@还原回来|把隐藏的@显示出来|@窗口恢复原样|帮忙恢复下@|把@从隐藏状态恢复|让@重新显示",
    "close": "关闭@|关掉@|把@关了|请把@关掉吧|@关一下|@这个窗口关掉|帮忙关闭@|把@窗口关了|请关闭@当前窗口|只关掉@这个窗口|@帮我关上|先关一下@吧|把@的窗口关闭一下|@窗口可以关了|把@关上吧",
    "quit": "退出@|把@退出|请彻底退出@|帮我完全退出@吧|将@整个退出|把@应用退出去|让@退出运行|帮忙退出@|@彻底退出吧|能退出@吗|把@彻底退出去|麻烦退出@程序|退出@这个软件|@帮我退出一下|给我退出@吧",
    "reject": "不要打开@|别退出@|我不想关闭@|先不要收起@|请勿隐藏@|不用最小化@|别把@藏起来|禁止退出@|@退出登录|退出@账号|@怎么关掉|@为什么没打开|@自动退出|@闪退了|@被隐藏了|@还在运行吗|@好像打不开|@收到消息了|帮我看下@|@里面有什么|@开着就好|保留@窗口|@登录失败|@占了多少内存|我没让你打开@|@已经关掉了|我说的是关闭@吗|明天打开@|过五分钟关闭@|等一下再退出@|如果打开@会怎样|@别动|@不用管了|把@卸载|@更新一下|给@发消息|@搜索一下|@打开设置|@播放音乐|@是什么|@|@崩溃了|昨天打开过@|帮我给@截个图|@的图标真好看|@变卡了|我只是说说打开@而已|禁止关闭@|@登录界面|检查@版本",
    "multi": "关闭@再打开#|请隐藏@然后退出#|把@和#都收起来|先打开@，再打开#|切换@或者#|退出@并打开#|打开@然后发消息|切换到@顺便截图|打开@再关闭它|打开@后搜索天气",
}
NAMES = {"微信": "WeChat", "计算器": "Calculator", "QQ音乐": "QQMusic", "WPS": "wpsoffice",
         "钉钉": "DingTalk", "腾讯会议": "TencentMeeting"}


HOLDOUT = {
    "open": "能帮我开一下@吗|给我把@启动起来|来个@|我要开@|想使用一下@|请帮忙运行@吧|麻烦你打开@这个应用|麻烦启动下@",
    "activate": "把@切上来|把焦点切换至@|我现在要回到@|给我调出@窗口|换回@|把@放到最前头去|跳回@|让@来到前台",
    "hide": "请让@隐藏一下|把@给我收了|暂时把@放一旁|让@在后台待着|麻烦你把@藏好|帮我隐藏下@窗口|@先一边待着|让@从我眼前消失一会",
    "restore": "重新展示@窗口|帮我从程序坞拉回@|把刚隐藏的@恢复出来|把@的窗口再显示出来|麻烦将@还原|能不能帮我恢复@吗|帮我让@重新可见|让@从最小化状态出来",
    "minimize": "能帮忙把@缩小到最小吗|麻烦把@放进Dock里|@缩到坞里|将@的窗口缩至最小|最小化一下@这个程序|把@缩到底栏|请把@窗口缩进程序坞|把@变成最小化状态",
    "close": "麻烦把@的窗口关掉|给我关上@窗口|关掉当前的@窗口|把@关一下吧|帮我关掉@当前这个窗口|@这个窗关了吧|我想关闭@窗口|关掉@就行",
    "quit": "完整退出@|我要退出@|把@整个儿退出去|请退出一下@应用|@现在可以退出了|退出正在运行的@|帮忙把@彻底退出|直接退出@吧",
    "reject": "别关掉@窗口|不要把@放到后台|@先留着|先不用切换到@|@请勿退出|我没说隐藏@|@是不是退出了|@还能用吗|@一直打不开|你知道怎么启动@么|刚刚关闭了@|@昨天被关了|@老是自己退出|我刚退出了@|退出@的帐号|@退出当前账号|@关闭通知|@需要更新|检查一下@是否打开|@好用吗|为什么要退出@|@还开着|要是打开@就好了|@安装在哪里|别动我的@|记得一会儿打开@|@里面找文件|把@图标换一下|保持@在前台|@总是提示退出|我说的不是@|截一下@窗口|@能否关掉|@现在最小化了|打开@的偏好设置|先别切换@",
    "multi": "打开@再隐藏#|收起@顺便最小化#|关闭@之后启动#|打开@然后退出|把@还有#切到前台|还原@并切到#|@和#都关掉|移到@再帮我输入文字",
}


BLIND = {
    "open": "把@这个软件开起来|帮着开一下@|现在我想启动@|让我打开下@|能不能运行@|麻烦帮我开@用一下",
    "activate": "快切回@吧|把@挪到最前头|让我回去用@|我要把@调出来|麻烦将@切至前台|带我去@",
    "hide": "帮我暂时收一下@|把@先放到旁边吧|能不能让@暂时隐藏|我想让@先从桌面消失|把@留在后台|先藏下@吧",
    "restore": "找回刚才最小化的@|帮我重新显示@这个程序|把@给我还原了吧|麻烦取消对@的隐藏|让@重新出现在桌面|将@的窗口还原一下",
    "minimize": "替我把@缩进Dock|帮我最小化这个@窗口|想将@最小化|把@收进程序坞里|把@缩成最小|能让@最小化吗",
    "close": "我想把@窗口关上|麻烦关掉@的这个窗口|把@当前这个窗口关闭|可以把@关掉吗|帮我把@这个窗口关一下|请关上@当前窗口",
    "quit": "我想彻底退出@|请把@程序退出吧|可以退出@吗|帮忙完全退出@这个应用|将@退出运行吧|现在请退出@",
    "reject": "请别给我关掉@|我可没说让你退出@|打开@之前问我|退出@的登录状态|@等会儿再开|我只想了解@|关闭@会有什么后果|@昨天运行过|@应该开着吧|我叫你退出@了吗|我从来没用过@|@的版本号|@已经最小化了|有办法打开@么|@的窗口还在|请保留@在后台|@一直在转圈|我准备退出@|@偶尔会崩|查查@为什么卡|别再切到@|@是不是被隐藏了|我今天用过@|@是做什么的",
    "multi": "先退出@再回到#|@和#先放后台|把@收起来并打开#|运行@然后帮我查天气|打开@之后截图|@跟#都退出",
}


async def main():
    catalog = json.loads(Path(sys.argv[1]).read_text()) if len(sys.argv) > 1 and not sys.argv[1].startswith("--") else {k.lower(): v for k, v in NAMES.items()}
    loop = asyncio.get_running_loop()
    start = time.perf_counter()
    await loop.run_in_executor(worker, router)
    print("init_ms", round(1000 * (time.perf_counter() - start)), "peak_MiB", round(resource.getrusage(0).ru_maxrss / 2**20))
    stats, times, failures = Counter(), [], {}
    cases = BLIND if "--blind" in sys.argv else HOLDOUT if "--holdout" in sys.argv else PHRASES
    for action, examples in cases.items():
        for phrase in examples.split("|"):
            async with client("dry-run", app_names=catalog, provider="rapid-mlx:local", decider="local") as (ws, s):
                s.capabilities.update({"app.control", "commands.only", "calculator.ax"})
                for name, target in NAMES.items():
                    text = phrase.replace("@", name).replace("#", "微信" if name != "微信" else "计算器")
                    expected = None if action in ("multi", "reject") else (
                        f'open "{target}"' if action == "open" else f'app "{action} {target}"')
                    before = time.perf_counter()
                    await send(ws, "input.text.append", text=text)
                    result, source = [], "exact"
                    async with asyncio.timeout(5):
                        while True:
                            event = json.loads(await ws.recv())
                            data = event["data"]
                            if event["type"] == "computer.commands":
                                for cmd in data["cmds"]:
                                    assert cmd["mode"] == "dry-run"
                                    result.append(cmd["line"])
                                    await ack(ws, cmd)
                            if event["type"] == "task.updated" and data["title"] == text and data["state"] in ("done", "stopped"):
                                if any("BGE" in note for note in data["notes"]):
                                    source = "bge"
                                break
                    elapsed = (time.perf_counter() - before) * 1000
                    if source == "bge":
                        times.append(elapsed)
                    status = "ok" if result == ([expected] if expected else []) else "wrong" if result else "skip"
                    stats[action, status, source if result else "reject"] += 1
                    if status != "ok":
                        failures.setdefault(phrase, (status, result))
    print("P50/P95 including WebSocket and ack ms", statistics.median(times), sorted(times)[int(len(times)*0.95)])
    for key in PHRASES:
        print(key, {f"{status}/{src}": n for (a, status, src), n in stats.items() if a == key})
    for label, (status, result) in failures.items():
        print(status, label, result)


if __name__ == "__main__":
    asyncio.run(main())
