import asyncio
import json
import struct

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


def test_latest_ime_version_refreshes(monkeypatch):
    import plistlib

    versions = iter(["1.9", "1.10", "2.0", "1.10", "bad", ""])

    def read(path):
        return plistlib.dumps({"CFBundleShortVersionString": next(versions)})

    monkeypatch.setattr(doubao.Path, "read_bytes", read)
    assert doubao.ime_user_agent() == "DoubaoIme/1.10"
    assert doubao.ime_user_agent() == "DoubaoIme/2.0"
    assert doubao.ime_user_agent() == "LocalSkydive"


@pytest.mark.parametrize("rate,width", [(24000, 2), (24000, 4), (48000, 4), (48000, 2)])
def test_ime_pcm_and_vocabulary(monkeypatch, rate, width):
    frames = []
    packets = []

    class Encoder:
        def opus_encoder_create(self, clock, channels, *_):
            assert (clock, channels) == (rate, 1)
            return 1

        def opus_encode(self, encoder, data, samples, *_):
            assert width == 2 and samples == rate // 50
            frames.append(data)
            return 1

        def opus_encode_float(self, encoder, data, samples, *_):
            assert width == 4 and samples == rate // 50
            frames.append(data)
            return 1

        def opus_encoder_destroy(self, encoder):
            frames.append(None)

    class Socket:
        async def send(self, packet):
            packets.append(doubao.parse(packet))

    g = doubao.Gateway()
    g.device, g.rate, g.token, g.lib = "test", 1, "test", Encoder()
    monkeypatch.setattr(doubao, "gateway", g)
    assert "disable_user_words" not in g.session()["extra"]
    assert g.session()["audio_info"]["sample_rate"] == 16000
    n = rate // 50 * width
    pcm = (bytes(range(256)) * 40)[: 2 * n + 64]

    async def run():
        stream = object.__new__(doubao.Stream)
        stream.rate, stream.width = rate, width
        stream.queue = asyncio.Queue()
        for chunk in (pcm[:400], pcm[400:], None):
            stream.queue.put_nowait(chunk)
        await stream.send(Socket(), "test")

    asyncio.run(run())
    assert json.loads(packets[-2][6])["extra"] == {"finish_audio": True, "force_asr_twopass": True}
    assert packets[-1][5] == b"FinishSession"
    assert frames == [pcm[:n], pcm[n : 2 * n], pcm[2 * n :].ljust(n, b"\0"), None]


@pytest.mark.parametrize("final", [True, False])
def test_final_beats_stale_preview_and_interim_alone_never_executes(monkeypatch, final):
    items = [{"text": "打开", "is_interim": True}]
    if final:
        items.append({"text": "打开 Anti Gravity", "is_interim": False})
    items.append({"text": "退出音乐", "is_interim": True})
    events = iter([{"result": json.dumps({"results": items})}, {"event": "SessionFinished"}])

    async def read(_):
        return next(events)

    async def preview(_):
        pass

    monkeypatch.setattr(doubao, "receive", read)
    stream = object.__new__(doubao.Stream)
    stream.preview = preview
    if final:
        assert asyncio.run(stream.results(None)) == "打开 Anti Gravity"
    else:
        with pytest.raises(doubao.RecognitionError):
            asyncio.run(stream.results(None))


@pytest.mark.parametrize("rate", [24000, 48000])
def test_native_floats_reach_doubao_unchanged(monkeypatch, rate):
    header = struct.pack(">HB", rate, 4)
    quiet = bytes(rate // 25 * 4)
    voice = struct.pack("<f", 0.25) * (rate // 25)
    captured = []

    async def recognize(self):
        assert self.rate == rate and self.width == 4
        while (part := await self.queue.get()) is not None:
            captured.append(part)
        return "打开音乐"

    monkeypatch.setattr(doubao.Stream, "run", recognize)

    async def run():
        async with client(
            stt=doubao.SPEC, provider="local-commands:qwen3-0.6b", decider="local", app_names={"音乐": "QQMusic"}
        ) as (ws, s):
            s.capabilities.update({"commands.only", "app.control"})
            await ws.send(HEADER.pack(4, 1, 1) + header + quiet)
            await ws.send(HEADER.pack(4, 2, 2) + header + voice)
            await send(ws, "input.audio.end")
            await until(ws, "live.transcript", final=True, text="打开音乐")
            cmd = (await until(ws, "computer.commands"))["cmds"][0]
            await ack(ws, cmd)
            await until(ws, "task.updated", state="done")
            assert b"".join(captured) == quiet + voice

    asyncio.run(asyncio.wait_for(run(), 5))


@pytest.mark.parametrize("first, retry, expected", [
    ("最小化电视。", "最小化 Teams。", "最小化 Teams。"),
    ("关闭电池", "关闭 Teams", "关闭 Teams"),
    ("关闭电池", "退出 Teams", "关闭电池"),
    ("关闭电池", "关闭未知应用", "关闭电池"),
    ("最小化 Teams", None, "最小化 Teams"),
    ("关闭浏览器的哔哩哔哩", None, "关闭浏览器的哔哩哔哩"),
    ("关闭电视", None, "关闭电视"),
])
def test_window_command_recheck(monkeypatch, first, retry, expected):
    calls = []

    async def transcribe(self, pcm, rate):
        calls.append((pcm, rate))
        assert "teams" in self.hotwords
        return retry

    monkeypatch.setattr(LocalTranscription, "transcribe", transcribe)

    async def run():
        names = {"teams": "360Teams"}
        if first == "关闭电视":
            names["电视"] = "TV"
        async with client(stt=doubao.SPEC, app_names=names) as (_, session):
            session.capabilities.add("commands.only")
            stream = object.__new__(doubao.Stream)
            assert await session.check_spoken_app(first, stream, b"audio") == expected
            assert calls == ([(b"audio", 24000)] if retry else [])

    asyncio.run(run())


@pytest.mark.parametrize("ended", [True, False])
def test_discovery_retry_preserves_audio_and_end(monkeypatch, ended):
    async def attempt(self):
        if not self.retries:
            self._prefix.extend(await self.queue.get())
            if ended:
                assert await self.queue.get() is None
                self._ended = True
            raise doubao.DiscoveryFailure(50700000)
        assert await self.queue.get() == b"first"
        if not ended:
            assert await self.queue.get() == b"tail"
        assert await self.queue.get() is None
        assert self.queue.empty()
        return "完成"

    async def run():
        stream = doubao.Stream(None)
        stream.queue.put_nowait(b"first")
        if not ended:
            stream.queue.put_nowait(b"tail")
        assert await stream.finish() == "完成"
        assert stream.retries == 1 and stream._prefix is None

    monkeypatch.setattr(doubao.Stream, "attempt", attempt)
    asyncio.run(run())


@pytest.mark.parametrize("code,detail,started,count", [
    (50700000, "service discovery failure", False, 2),
    (50700000, "service discovery failure", True, 1),
    (50700000, "other error", False, 1),
    (40200011, "concurrency quota exceeded", False, 1),
])
def test_only_retry_early_discovery_once(monkeypatch, code, detail, started, count):
    from openskydive.audio.doubao_protocol import field

    calls = []

    class Socket:
        async def recv(self):
            if started and not calls:
                calls.append("preview")
                return field(7, json.dumps({"results": [{"text": "开", "is_interim": True}]}))
            calls.append("error")
            return field(4, "TaskFailed") + field(5, code) + field(6, detail)

    async def attempt(self):
        return await self.results(Socket())

    async def run():
        stream = doubao.Stream(lambda _: asyncio.sleep(0))
        with pytest.raises(doubao.RecognitionError) as exc:
            await stream.finish()
        assert exc.value.code == code and calls.count("error") == count

    monkeypatch.setattr(doubao.Stream, "attempt", attempt)
    asyncio.run(run())
