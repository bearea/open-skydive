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


def test_mode_change_discards_plan(monkeypatch):
    sink = SimpleNamespace(s=SimpleNamespace(mode="dry-run"), preview_queue=None)

    def change(*args):
        sink.s.mode = "background"
        return "开甲"

    monkeypatch.setattr(lp, "planner", lambda: SimpleNamespace(plan=change))
    provider = lp.LocalProvider(lp.prepare("请打开微信", NAMES), sink)

    async def run():
        assert not [x async for x in provider.stream([], images=[], max_tokens=128)]
        assert sink.preview_queue is None

    asyncio.run(run())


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
