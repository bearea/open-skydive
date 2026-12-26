import asyncio

import pytest

from openskydive import instant
from openskydive.server import intent_router
from test_instant import NoNetwork, ack, client, send, until


@pytest.mark.parametrize("text", ["最小化微信会怎样", "怎样恢复微信", "我准备退出微信", "关闭微信会有什么后果", "有办法打开微信么", "请勿关闭微信", "退出微信帐号", "微信自动退出", "退出微信然后打开计算器", "不要隐藏微信", "微信和计算器都关掉"])
def test_unsupported_speech_abstains_before_encoding(text):
    assert intent_router.preview(text, {"微信": "WeChat", "计算器": "Calculator"}) is None


def test_longest_name_and_quit_guard():
    assert intent_router.extract("把QQ音乐放到后台", {"音乐": "Music", "qq音乐": "QQMusic"})[1] == "QQMusic"
    assert intent_router.Prediction("quit", "WeChat", 0.99, 0.2).intent("关了微信") is None
    assert intent_router.Prediction("hide", "WeChat", 0.99, 0.01).intent("把微信收了") is None


@pytest.mark.parametrize("mode", ["dry-run", "background"])
def test_grounded_semantic_action_preserves_requested_mode(monkeypatch, mode):
    NoNetwork(monkeypatch)
    calls = []

    def predict(text, names):
        calls.append(text)
        return instant.Intent("app", text="hide WeChat")

    from openskydive.server import local_planner
    monkeypatch.setattr(local_planner, "app_steps", lambda _: None)
    monkeypatch.setattr(intent_router, "preview", predict)

    async def run():
        async with client(mode, provider="rapid-mlx:local", decider="local", app_names={"微信": "WeChat"}) as (ws, session):
            session.capabilities.update({"commands.only", "app.control"})
            await send(ws, "input.text.append", text="微信先放一边去")
            cmd = (await until(ws, "computer.commands"))["cmds"][0]
            assert cmd["mode"] == mode and cmd["line"] == 'app "hide WeChat"'
            await ack(ws, cmd)
            await until(ws, "task.updated", state="done")
            assert calls == ["微信先放一边去"]

    asyncio.run(run())


@pytest.mark.parametrize("action, label, expected", [
    ("hide", "hide", "hide WeChat"),
    ("hide", "quit", None),
    ("hide", None, None),
    ("quit", "quit", None),
    ("close", "close", None),
])
def test_confirmation_only(monkeypatch, action, label, expected):
    from types import SimpleNamespace
    import legacy_intent as text_intent

    calls = []
    model = SimpleNamespace(predict=lambda text: calls.append(text) or label)
    monkeypatch.setattr(text_intent, "classifier", lambda: model)
    guess = intent_router.Prediction(action, "WeChat", .85, .01)
    intent = text_intent.fallback(guess, "藏一下应用", "藏一下微信")
    assert calls == ["藏一下应用"]
    assert (intent.text if intent else None) == expected
    if intent:
        assert intent.source == "Qwen3-0.6B"


def test_missing_model_and_weak_candidate(monkeypatch):
    import legacy_intent as text_intent

    def missing():
        raise FileNotFoundError()

    monkeypatch.setattr(text_intent, "classifier", missing)
    guess = intent_router.Prediction("hide", "WeChat", .85, .01)
    assert text_intent.fallback(guess, "收起应用", "收起微信") is None
    monkeypatch.setattr(text_intent, "classifier", lambda: pytest.fail("unexpected inference"))
    guess = intent_router.Prediction("hide", "WeChat", .50, .01)
    assert text_intent.fallback(guess, "应用", "微信") is None


@pytest.mark.parametrize("mode", ["dry-run", "background"])
def test_unclear_command_and_sms_never_prompt_for_vl(monkeypatch, mode):
    offline = NoNetwork(monkeypatch)

    async def run():
        names = {"信息": "Messages", "短信": "Messages", "teams": "360Teams"}
        async with client(mode, provider="rapid-mlx:local", decider="local", app_names=names) as (ws, session):
            session.capabilities.update({"commands.only", "app.control"})
            for text in ["删除短信", "清空废纸篓", "打开计时", "打开电视", "看看当前屏幕有什么"]:
                await send(ws, "input.text.append", text=text)
                reply = (await asyncio.wait_for(until(ws, "say"), 2))["text"]
                assert "VL" not in reply
                assert reply == ("已拦截删除操作" if text.startswith(("删除", "清空")) else "没听清，请再说一次")
                await until(ws, "task.updated", state="stopped", title=text)
            for text, target in [("看看我的短信消息", "Messages"), ("帮我看看 Teams 消息", "360Teams"), ("打开 Teams。", "360Teams"), ("打开信息", "Messages")]:
                await send(ws, "input.text.append", text=text)
                cmd = (await until(ws, "computer.commands"))["cmds"][0]
                assert cmd["line"] == f'open "{target}"'
                await ack(ws, cmd)
                await until(ws, "task.updated", state="done", title=text)

    asyncio.run(run())
    assert not offline.calls


def test_background_requires_explicit_matching_action(monkeypatch):
    from types import SimpleNamespace
    from openskydive.server import local_planner

    names = {"微信": "WeChat"}
    monkeypatch.setattr(intent_router, "preview", lambda *args: None)
    monkeypatch.setattr(local_planner, "planner", lambda: SimpleNamespace(plan=lambda *_: "藏甲"))
    assert local_planner.resolve("暂时隐藏一下微信吧", names)[1][0].text == "hide WeChat"
    for text in ["退出微信", "最小化微信", "看看微信", "微信卡住了", "先收起微信再打开微信"]:
        assert local_planner.resolve(text, names) is None


def test_view_requests_use_current_catalog_and_require_a_single_target():
    names = {"信息": "Messages", "音乐": "Music", "qq音乐": "QQMusic"}
    for text in ["不要打开音乐", "查看银行卡信息", "看看音乐和信息", "看看新应用", "怎么查看信息"]:
        assert intent_router.view_target(text, names) is None
    names["新应用"] = "NewApp"
    assert intent_router.view_target("看看新应用", names) == "NewApp"
    assert intent_router.view_target("看一下 QQ 音乐", names) == "QQMusic"
    assert intent_router.view_target("新应用里有没有新消息", names) == "NewApp"


def test_local_delete_denied_even_without_confirmations():
    from openskydive.commands import parse_line
    from openskydive.server.dispatch import WireGate

    async def run():
        async with client("background", provider="rapid-mlx:local", decider="local") as (_, session):
            session.confirmations = False
            gate = WireGate(session, None)
            for line in ["press cmd+delete", "press cmd+shift+delete", "press rightcmd+delete"]:
                cmd = parse_line(line)
                assert gate.ordered_verdict(cmd, await gate.assess(cmd)).action == "deny"
            assert (await gate.assess(parse_line("click 10 10"), under='button "删除"')).action == "deny"

    asyncio.run(run())
