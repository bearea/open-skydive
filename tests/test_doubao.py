import asyncio
import json

import pytest

from openskydive.audio import doubao
from openskydive.audio.local_speech import LocalTranscription
from openskydive.audio.stt import voice_stays_local
from openskydive.server.session import HEADER
from test_instant import ack, client, send, until


def test_second_pass_wins_over_stale_interim(monkeypatch):
    events = iter(
        [
            {"result": json.dumps({"results": [{"text": "打开电视"}]})},
            {"result": json.dumps({"results": [{"text": "打开Teams", "extra": {"nonstream_result": True}}]})},
            {"result": json.dumps({"results": [{"text": "打开电视"}]})},
            {"event": "SessionFinished"},
        ]
    )

    async def read(_):
        return next(events)

    async def run():
        captions = []

        async def preview(text):
            captions.append(text)

        stream = object.__new__(doubao.Stream)
        stream.preview = preview
        assert await stream.results(None) == "打开Teams"
        assert captions == ["打开电视"]

    monkeypatch.setattr(doubao, "receive", read)
    asyncio.run(run())


@pytest.mark.parametrize("offline", [False, True])
def test_only_complete_voice_executes_once(monkeypatch, offline):
    calls = []

    async def recognize(self):
        calls.append("voice")
        await self.preview("退出音乐")
        while await self.queue.get() is not None:
            pass
        if offline:
            raise ConnectionError()
        return "打开音乐"

    async def fallback(self, pcm, rate):
        calls.append("fallback")
        assert rate == 24000
        return "打开音乐"

    monkeypatch.setattr(doubao.Stream, "run", recognize)
    monkeypatch.setattr(LocalTranscription, "transcribe", fallback)

    async def run():
        async with client(
            stt=doubao.SPEC, provider="local-commands:qwen3-0.6b", decider="local", app_names={"音乐": "QQMusic"}
        ) as (ws, s):
            s.capabilities.update({"commands.only", "app.control"})
            assert not voice_stays_local(s.cfg)
            await ws.send(HEADER.pack(2, 1, 1) + bytes(1920))
            await send(ws, "input.audio.end")
            await until(ws, "error", code="audio")
            assert not calls
            for i in [2, 3]:
                await ws.send(HEADER.pack(2, i, i) + b"\x00\x20" * 960)
                await until(ws, "live.transcript", final=False, text="退出音乐")
                if i == 2:
                    await send(ws, "input.audio.cancel")
            await send(ws, "input.audio.end")
            await until(ws, "live.transcript", final=True, text="打开音乐")
            cmd = (await until(ws, "computer.commands"))["cmds"][0]
            assert cmd["line"] == 'open "QQMusic"'
            await ack(ws, cmd)
            await until(ws, "task.updated", state="done")
            assert calls == ["voice", "voice"] + (["fallback"] if offline else [])

    asyncio.run(asyncio.wait_for(run(), 5))
