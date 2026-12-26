"""Local text input, mock execution only. No access to audio devices."""
import asyncio

import pytest

from openskydive import instant
from openskydive.commands import Command, parse_line
from openskydive.volume import output_level
from test_instant import NoNetwork, ack, client, send, until


@pytest.mark.parametrize("expected, phrases", [
    ("+6", ["声音大一点", "放声音大一点", "大声点", "音量加一点", "放大声一点", "帮我把声音调大点", "请调高音量。", "电脑声音大些"]),
    ("-6", ["声音小一点", "放声音小一点", "小声点", "放小声点", "调低音量", "把音乐的声音放小一点", "声音轻一点"]),
    ("-12", ["音量降低两档", "声音调小2格", "音量减12%"]),
    ("+10", ["把音量调高百分之十", "音量增加10个百分点"]),
    ("30", ["把声音调到百分之三十", "把音量设置为30％", "声音调成30", "系统音量30%"]),
    ("50", ["声音调到一半", "音量百分之五十"]),
    ("mute", ["静音", "把声音关掉", "开启静音模式"]),
    ("unmute", ["取消静音", "恢复声音", "关闭静音模式"]),
    ("get", ["现在音量是多少？", "音量多大", "当前音量多少"]),
])
def test_spoken_output(expected, phrases):
    for phrase in phrases:
        intent = instant.app_action(phrase, {"音乐": "QQMusic"})
        assert intent == instant.Intent("app", text=f"volume {expected}"), phrase
        assert isinstance(parse_line(instant.plan(intent, 64, 64)[0]), Command)


def test_bounded_output_and_context():
    for phrase in ["停止播放", "关闭音乐", "不要静音", "声音调到101", "调小麦克风音量", "字体大一点", "再小一点"]:
        assert output_level(phrase) is None
    assert output_level("再小一点", followup=True) == "-6"
    for arg in ["-101", "101", "01", "get 30", "mute;quit", "-0", "1.5"]:
        assert not isinstance(parse_line(f'app "volume {arg}"'), Command)


def test_volume_with_music_and_followup(monkeypatch):
    NoNetwork(monkeypatch)

    async def run():
        async with client("background", app_names={"音乐": "QQMusic", "qq音乐": "QQMusic"},
                          provider="local-commands:qwen3-0.6b", decider="local") as (ws, session):
            session.capabilities.update({"commands.only", "app.control"})
            for text, actions in [("播放音乐，然后声音小一点", ["play QQMusic", "volume -6"]),
                                  ("再大一点", ["volume +6"]), ("音量调到百分之三十", ["volume 30"]),
                                  ("静音", ["volume mute"]), ("取消静音", ["volume unmute"]),
                                  ("关闭音乐", ["pause QQMusic"])]:
                await send(ws, "input.text.append", text=text)
                for action in actions:
                    cmd = (await until(ws, "computer.commands"))["cmds"][0]
                    assert cmd["line"] == f'app "{action}"'
                    await ack(ws, cmd)
                await until(ws, "task.updated", title=text, state="done")

    asyncio.run(run())
