import asyncio

import pytest

from openskydive import instant
from openskydive.commands import parse_line
from openskydive.server import parallel_intent as pi
from openskydive.server.dispatch import WireGate, WireSink
from openskydive.server.quit_policy import explicit_quits, permits_plan
from test_instant import NoNetwork, client
from test_local_planner import replay

NAMES = {"微信": "WeChat", "teams": "360Teams", "计算器": "Calculator", "新装应用": "Fresh", "燕讯": "csrcbstation"}


@pytest.mark.parametrize(
    "text, expected",
    [
        ("退出微信", ["WeChat"]),
        ("彻底退出 Teams。", ["360Teams"]),
        ("quit Teams", ["360Teams"]),
        ("把计算器退出去吧", ["Calculator"]),
        ("退出微信然后关闭计算器", ["WeChat"]),
        ("退出微信启动Teams", ["WeChat"]),
        ("切到微信，接着退出程序", ["WeChat"]),
        ("最小化微信，退出计算器", ["Calculator"]),
        ("退出微信和计算器", ["WeChat", "Calculator"]),
        ("先打开微信再退出它", ["WeChat"]),
        ("退出微信，Teams 也一样", ["WeChat"]),
        ("退出新装应用", ["Fresh"]),
        ("把微信收起来，Teams 给我打开就好", []),
        ("退出微信登录", []),
        ("不要退出微信", []),
        ("微信退出账号", []),
        ("微信退一下", []),
        ("退出微信，算了还是隐藏", []),
        ("帮我关闭微信", []),
        ("退出微信还是计算器", []),
        ("退出微信计算器", []),
        ("关闭燕讯", []),
        ("把它退出", []),
        ("微信刚退出了", []),
    ],
)
def test_quit_scope(text, expected):
    assert list(explicit_quits(text, NAMES).elements()) == expected


def test_approval_cannot_be_reused_for_another_app_or_step():
    quit_wechat = instant.Intent("app", text="quit WeChat")
    quit_teams = instant.Intent("app", text="quit 360Teams")
    assert not permits_plan("退出微信，收起Teams", NAMES, [quit_wechat, quit_teams])
    assert not permits_plan("退出微信", NAMES, [quit_wechat, quit_wechat])


def test_unauthorized_quit_stops_the_whole_batch_before_dispatch(monkeypatch):
    NoNetwork(monkeypatch)
    monkeypatch.setattr(
        pi,
        "resolve",
        lambda *args, **kwargs: (
            "mock",
            [instant.Intent("app", text="quit WeChat"), instant.Intent("app", text="quit 360Teams")],
        ),
    )

    async def run():
        async with client("background", app_names=NAMES, provider="local-commands:qwen3-0.6b", decider="local") as (
            ws,
            s,
        ):
            s.capabilities.update({"commands.only", "app.control"})
            assert await replay(ws, "退出微信，隐藏Teams") == ("stopped", [])
            assert await replay(ws, "退出微信和Teams") == ("done", ['app "quit WeChat"', 'app "quit 360Teams"'])

    asyncio.run(run())


def test_shortcuts_and_out_of_scope_quit_cannot_bypass_execution_guard(monkeypatch):
    NoNetwork(monkeypatch)

    async def run():
        async with client("background", app_names=NAMES, provider="local-commands:qwen3-0.6b", decider="local") as (
            _,
            s,
        ):
            s.capabilities.update({"commands.only", "app.control"})
            gate = WireGate(s, None)
            sink = WireSink(s)
            sink.app_action = "quit WeChat"
            assert (await sink.execute(parse_line('app "quit WeChat"'), None)).error == "not_requested"
            for held, line in [
                (None, "press cmd+q"),
                (None, "press rightcmd+q"),
                ("cmd", "press q"),
                ("rightcmd", "hold q"),
            ]:
                s.held.clear()
                if held:
                    s.held.add(held)
                cmd = parse_line(line)
                assert (await gate.assess(cmd)).action == "deny"
                assert (await sink.execute(cmd, None)).error == "not_requested"
            s.held.clear()

    asyncio.run(run())
