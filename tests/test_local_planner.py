import asyncio
import json
from types import SimpleNamespace

import pytest
from test_instant import NoNetwork, ack, client, send

from openskydive.server import intent_router, local_planner as lp

NAMES = {"微信": "WeChat", "计算器": "Calculator", "音乐": "Music", "qq音乐": "QQMusic"}


@pytest.mark.parametrize("text", [
    "不要打开微信", "退出微信然后删除文件", "关掉微信再打开未安装的工具",
    "微信和计算器", "打开微信的文档", "退出微信账号", "打开微信然后截图",
    "打开微信再隐藏计算器再打开音乐再退出微信再隐藏音乐", "启动微信\n退出微信",
])
def test_unsupported_request_is_not_truncated(text):
    assert lp.prepare(text, NAMES) is None


def test_catalog_and_slots():
    assert lp.prepare("请收起微信，再切到QQ音乐", NAMES) == (
        "请收起甲,再切到乙", ["WeChat", "QQMusic"], ["请收起甲", "切到乙"])


@pytest.mark.parametrize("output, expected", [
    ("藏甲开乙", ['app "hide WeChat"', 'open "Calculator"']),
    ("藏甲退乙", []), ("藏甲关乙", []), ("藏甲", []), ("藏乙开甲", []), ("", []),
])
def test_native_planner_previews_entire_valid_plan_only(monkeypatch, output, expected):
    NoNetwork(monkeypatch)
    calls = []

    def predict(masked, clauses):
        calls.append(masked)
        return output

    monkeypatch.setattr(lp, "planner", lambda: SimpleNamespace(plan=predict))

    async def run():
        async with client("dry-run", app_names=NAMES, provider="rapid-mlx:local", decider="local") as (ws, s):
            s.capabilities.update({"commands.only", "app.control"})
            await send(ws, "input.text.append", text="收起微信然后打开计算器")
            result = []
            active = False
            async with asyncio.timeout(5):
                while True:
                    event = json.loads(await ws.recv())
                    data = event["data"]
                    if event["type"] == "task.updated" and data["state"] == "active":
                        active = True
                    if event["type"] == "computer.commands":
                        assert active
                        for cmd in data["cmds"]:
                            assert cmd["mode"] == "dry-run"
                            if not cmd["line"].startswith("done "):
                                result.append(cmd["line"])
                            await ack(ws, cmd)
                    if event["type"] == "task.updated" and data["state"] in ("done", "stopped"):
                        assert data["state"] == ("done" if expected else "stopped")
                        break
            assert result == expected
            assert calls == ["收起甲然后打开乙"]

    asyncio.run(run())


def test_no_fallback_for_clear_bge_match(monkeypatch):
    guess = intent_router.Prediction("hide", "WeChat", .9, .1)
    monkeypatch.setattr(intent_router, "router", lambda: SimpleNamespace(rank=lambda *_: guess))
    monkeypatch.setattr(lp, "planner", lambda: pytest.fail("planner called"))
    assert intent_router.preview("让微信放一边", NAMES).text == "hide WeChat"


async def replay(ws, text, ok=True):
    await send(ws, "input.text.append", text=text)
    result = []
    async with asyncio.timeout(5):
        while True:
            e = json.loads(await ws.recv())
            d = e["data"]
            if e["type"] == "computer.commands":
                for cmd in d["cmds"]:
                    assert cmd["mode"] == "background"
                    result.append(cmd["line"])
                    await ack(ws, cmd, ok=ok, error=None if ok else "not_running")
            if e["type"] == "task.updated" and d["title"] == text and d["state"] in ("done", "stopped"):
                return d["state"], result


@pytest.mark.parametrize("case", ["success", "failure", "mode_change", "bad_tail"])
def test_background_execution(monkeypatch, case):
    NoNetwork(monkeypatch)

    async def run():
        async with client("background", app_names=NAMES, provider="local-commands:qwen3-0.6b", decider="local") as (ws, s):
            s.capabilities.update({"commands.only", "app.control"})

            def predict(*args):
                if case == "mode_change":
                    s.mode = "dry-run"
                return "开甲藏乙" if case != "bad_tail" else "开甲退乙"

            monkeypatch.setattr(lp, "planner", lambda: SimpleNamespace(plan=predict))
            state, lines = await replay(ws, "先打开计算器再隐藏微信", ok=case != "failure")
            expected = ['open "Calculator"', 'app "hide WeChat"']
            assert state == ("done" if case == "success" else "stopped")
            assert lines == (expected if case == "success" else expected[:1] if case == "failure" else [])

    asyncio.run(run())


def test_short_commands_and_prohibited_power_requests(monkeypatch):
    NoNetwork(monkeypatch)
    from openskydive.commands import parse_line
    from openskydive.server.dispatch import WireGate

    async def run():
        names = {**NAMES, "teams": "360Teams", "antigravity": "Antigravity", "gpt": "ChatGPT"}
        async with client("background", app_names=names, provider="local-commands:qwen3-0.6b", decider="local") as (ws, s):
            s.capabilities.update({"commands.only", "app.control"})
            assert await replay(ws, "开微信") == ("done", ['open "WeChat"'])
            assert await replay(ws, "打开 Antigravity") == ("done", ['open "Antigravity"'])
            for text, target in (("看看Antigravity。", "Antigravity"), ("看一下 GPT。", "ChatGPT"),
                                 ("看微信。", "WeChat"), ("看 Teams", "360Teams"), ("看teams", "360Teams"),
                                 ("帮我看下微信", "WeChat"), ("看一看计算器", "Calculator")):
                assert await replay(ws, text) == ("done", [f'app "activate {target}"'])
            for text in ("先开微信再重启电脑", "关闭电脑", "关 机", "restart my Mac", "shutdown -h now", "reboot"):
                assert await replay(ws, text) == ("stopped", [])
            gate = WireGate(s, None)
            for line in ['type "sudo shutdown -h now"', 'open "重启电脑"']:
                assert (await gate.assess(parse_line(line))).action == "deny"

    asyncio.run(run())


def test_context_and_mixed_tools(monkeypatch):
    monkeypatch.setattr(intent_router, "preview", lambda *a: None)
    monkeypatch.setattr(lp, "planner", lambda: SimpleNamespace(plan=lambda text, _: "关甲" if "关" in text else "开甲"))
    assert lp.resolve("把刚才那个关掉", NAMES) is None
    assert lp.resolve("把刚才那个关掉", NAMES, previous="WeChat")[1][0].text == "close WeChat"
    assert lp.resolve("打开计算器再关掉它", NAMES, previous="WeChat")[1][-1].text == "close Calculator"
    assert lp.resolve("打开微信然后用计算器算100*100", NAMES, True)[1][-1].text == "100*100"
    assert lp.resolve("打开微信然后用计算器算100*100", NAMES) is None
    assert lp.resolve("打开微信然后定位聊天", NAMES) is None


def test_joint_and_segmented_planning(monkeypatch):
    model = object.__new__(lp.Planner)
    calls = []

    def generate(text, count):
        calls.append((text, count))
        return {"打开甲": "开甲", "收起甲": "藏甲", "打开甲再收起乙": "开甲藏乙"}[text]

    model.generate = generate
    masked, _, clauses = lp.prepare("打开微信再收起计算器", NAMES)
    monkeypatch.setenv("OPENSKYDIVE_QWEN_PLANNING", "joint")
    assert model.plan(masked, clauses) == "开甲藏乙"
    assert calls == [(masked, 2)]
    monkeypatch.delenv("OPENSKYDIVE_QWEN_PLANNING")
    assert model.plan(masked, clauses) == "开甲藏乙"
    assert calls[1:] == [("打开甲", 1), ("收起甲", 1)]


def test_power_filter_preserves_app_boundaries_and_music_target():
    from openskydive.server.deletion import system_power
    from openskydive.instant import app_action

    assert not system_power('app "restore Boot Camp Assistant"')
    for text in ("reboot", "sudo reboot", "重启电脑", "turn off the Mac", "shutdown /s"):
        assert system_power(text)
    assert app_action("国际象棋播放音乐", {"国际象棋": "Chess"}) is None


def test_site_name_prefers_matching_local_homepage(monkeypatch):
    from openskydive.server import navigation
    from openskydive.server.deletion import system_power

    assert not system_power("关闭系统设置")
    monkeypatch.setattr(navigation, "candidates", lambda _: [
        ("Messages", "https://message.example.org/"), ("Home", "https://www.example.org/")])
    assert intent_router.website("浏览器打开example网站").text == "https://www.example.org/"


def test_grounded_colloquial_request_prefers_planner(monkeypatch):
    monkeypatch.setattr(lp, "planner", lambda: SimpleNamespace(plan=lambda *_: "缩甲"))
    monkeypatch.setattr(intent_router, "preview", lambda *_: pytest.fail("unnecessary fallback"))
    source, steps = lp.resolve("帮忙把计算器缩到最下面", NAMES)
    assert source == "Qwen3-0.6B Planner"
    assert steps[0].text == "minimize Calculator"
