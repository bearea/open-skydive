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
def test_semantic_preview_is_dry_run_only(monkeypatch, mode):
    NoNetwork(monkeypatch)
    calls = []

    def predict(text, names):
        calls.append(text)
        return instant.Intent("app", text="hide WeChat")

    monkeypatch.setattr(intent_router, "preview", predict)

    async def run():
        async with client(mode, provider="rapid-mlx:local", decider="local", app_names={"微信": "WeChat"}) as (ws, session):
            session.capabilities.update({"commands.only", "app.control"})
            await send(ws, "input.text.append", text="微信先放一边去")
            if mode == "background":
                assert "VL" in (await until(ws, "say"))["text"]
                assert not calls
                return
            cmd = (await until(ws, "computer.commands"))["cmds"][0]
            assert cmd["mode"] == "dry-run" and cmd["line"] == 'app "hide WeChat"'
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
    from openskydive.server import text_intent

    calls = []
    model = SimpleNamespace(predict=lambda text: calls.append(text) or label)
    monkeypatch.setattr(text_intent, "classifier", lambda: model)
    guess = intent_router.Prediction(action, "WeChat", .85, .01)
    intent = intent_router.fallback(guess, "藏一下应用", "藏一下微信")
    assert calls == ["藏一下应用"]
    assert (intent.text if intent else None) == expected
    if intent:
        assert intent.source == "Qwen3-0.6B"


def test_missing_model_and_weak_candidate(monkeypatch):
    from openskydive.server import text_intent

    def missing():
        raise FileNotFoundError()

    monkeypatch.setattr(text_intent, "classifier", missing)
    guess = intent_router.Prediction("hide", "WeChat", .85, .01)
    assert intent_router.fallback(guess, "收起应用", "收起微信") is None
    monkeypatch.setattr(text_intent, "classifier", lambda: pytest.fail("unexpected inference"))
    guess = intent_router.Prediction("hide", "WeChat", .50, .01)
    assert intent_router.fallback(guess, "应用", "微信") is None
