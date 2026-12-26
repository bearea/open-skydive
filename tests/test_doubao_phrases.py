import asyncio
import json
import subprocess
from types import SimpleNamespace

import pytest

from openskydive.audio import doubao
from openskydive.audio import doubao_phrases as p


@pytest.fixture
def dictionary(tmp_path, monkeypatch):
    folder = tmp_path / "account" / "engine_storage.leveldb"
    folder.mkdir(parents=True)
    word = folder / "CURRENT"
    word.write_text("初始")
    now = [0]
    reads = []

    def read(folder, files):
        reads.append(files)
        return ((folder / "CURRENT").read_text(),)

    monkeypatch.setattr(p, "ROOT", tmp_path)
    monkeypatch.setattr(p, "OPT_IN", tmp_path / "enabled")
    monkeypatch.setattr(p, "HELPER", tmp_path / "reader")
    p.HELPER.touch()
    monkeypatch.setattr(p, "time", SimpleNamespace(monotonic=lambda: now[0]))
    monkeypatch.setattr(p, "read_snapshot", read)
    return p.PhraseCache(), word, now, reads


def test_hourly_refresh_and_switch(dictionary):
    cache, word, now, reads = dictionary
    assert cache.current() == () and not reads
    p.OPT_IN.touch()
    assert cache.current() == ("初始",)
    word.write_text("新常用语")
    now[0] = 3599
    assert cache.current() == ("初始",)
    now[0] = 3600
    assert cache.current() == ("新常用语",)
    now[0] = 7200
    assert cache.current() == ("新常用语",)
    assert len(reads) == 2
    p.OPT_IN.unlink()
    assert cache.current() == ()
    p.OPT_IN.touch()
    assert cache.current() == ("新常用语",)
    assert len(reads) == 3


@pytest.mark.parametrize("problem", ["removed", "accounts", "timeout", "link"])
def test_refresh_failure_drops_stale_words(dictionary, monkeypatch, problem):
    cache, word, now, reads = dictionary
    p.OPT_IN.touch()
    assert cache.current() == ("初始",)
    now[0] += 3600
    if problem == "removed":
        word.unlink()
    elif problem == "accounts":
        (p.ROOT / "other" / "engine_storage.leveldb").mkdir(parents=True)
    elif problem == "link":
        (word.parent / "link").symlink_to(word)
    else:
        word.write_text("新常用语")

        def fail(*args):
            reads.append(None)
            raise subprocess.TimeoutExpired("reader", 1.5)

        monkeypatch.setattr(p, "read_snapshot", fail)
    assert cache.current() == ()
    n = len(reads)
    assert cache.current() == () and len(reads) == n


def test_short_phrases():
    assert p.short_phrases(
        [" 词条 ", "词条", "ABC++", "多\n行", "https://example.com", "a@b.c", "12345678", None, "x" * 30]
    ) == ("词条", "ABC++")
    assert len(p.short_phrases([str(i) for i in range(300)])) == 256


@pytest.mark.parametrize("words", [(), ("测试词", "DeepSeek")])
def test_session_sends_only_common_words(monkeypatch, words):
    captured = []
    events = iter(["TaskStarted", "SessionStarted", "SessionFinished"])

    class WS:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

        async def send(self, raw):
            captured.append(doubao.parse(raw))

        async def recv(self):
            return json.dumps({"event": next(events)})

    async def send(*args):
        pass

    monkeypatch.setattr(doubao, "connect", lambda *args, **kwargs: WS())
    monkeypatch.setattr(doubao.gateway, "start", lambda: None)
    for name in ("device", "rate", "token"):
        monkeypatch.setattr(doubao.gateway, name, "dummy", raising=False)
    monkeypatch.setattr(doubao.phrases, "current", lambda: words)
    monkeypatch.setattr(doubao.Stream, "send", send)

    async def run():
        stream = doubao.Stream(None)
        await stream.finish()
        assert stream.sent_words == len(words)

    asyncio.run(run())
    assert captured[1][5] == b"StartSession"
    extra = json.loads(captured[1][6])["extra"]
    if words:
        assert extra["disable_user_words"] is False
        assert json.loads(extra["context_info"]) == {"hotwords": {"common_words": list(words), "user_words": []}}
    else:
        assert "context_info" not in extra
