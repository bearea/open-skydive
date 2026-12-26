import asyncio
import base64
import json
import subprocess
from pathlib import Path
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
    monkeypatch.setattr(p, "HELPER", tmp_path / "reader")
    p.HELPER.touch()
    monkeypatch.setattr(p, "time", SimpleNamespace(monotonic=lambda: now[0]))
    monkeypatch.setattr(p, "read_snapshot", read)
    return p.PhraseCache(), word, now, reads


def test_snapshot_refreshes_on_either_dictionary_change(dictionary):
    cache, word, now, reads = dictionary
    assert cache.current() == ("初始",)
    now[0] = 7200
    assert cache.current() == ("初始",)
    assert len(reads) == 1
    word.write_text("新常用语")
    assert cache.current() == ("新常用语",)
    learned = word.parent.parent / "usr.dat"
    learned.write_bytes(b"first")
    assert cache.current() == ("新常用语",)
    learned.write_bytes(b"replacement")
    assert cache.current() == ("新常用语",)
    assert len(reads) == 4
    learned.unlink()
    cache.current()
    assert len(reads) == 5


def test_reader_uses_copy_only(tmp_path, monkeypatch):
    folder = tmp_path / "engine_storage.leveldb"
    folder.mkdir()
    (folder / "CURRENT").write_bytes(b"phrase")
    (tmp_path / "usr.dat").write_bytes(b"learned")
    (tmp_path / "unrelated").touch()
    snapshots = []

    def run(args, cwd, **kwargs):
        dest = Path(cwd) / "snapshot"
        snapshots.append(dest)
        assert (dest / "engine_storage.leveldb/CURRENT").read_bytes() == b"phrase"
        assert (dest / "usr.dat").read_bytes() == b"learned"
        assert not (dest / "unrelated").exists()
        (dest / "usr.dat").write_bytes(b"changed")
        return SimpleNamespace(stdout=b"[]")

    monkeypatch.setattr(p.subprocess, "run", run)
    assert p.read_snapshot(folder, p.stamp(folder)) == ()
    assert (tmp_path / "usr.dat").read_bytes() == b"learned"
    assert not snapshots[0].exists()


@pytest.mark.parametrize("problem", ["removed", "accounts", "timeout", "link"])
def test_refresh_failure_drops_stale_words(dictionary, monkeypatch, problem):
    cache, word, now, reads = dictionary
    assert cache.current() == ("初始",)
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


def test_native_hints_keep_all_asr_entries_but_no_other_fields():
    hints = [{"word": str(i), "class": "other", "id": 1} for i in range(300)]
    hints[0]["frequency"] = 5
    result = p.native_hints([*hints, None, {}, {"word": 1, "class": "other"}])
    assert len(result) == 300
    assert result[0] == {"word": "0", "class": "other", "frequency": 5}
    assert result[-1] == {"word": "299", "class": "other"}


@pytest.mark.parametrize(
    "words", [(), ({"word": "测试词", "class": "other"}, {"word": "DeepSeek", "class": "other", "frequency": 2})]
)
def test_session_sends_native_context(monkeypatch, words):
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
    assert "context_info" not in extra
    if words:
        assert extra["disable_user_words"] is False
        context = json.loads(base64.b64decode(extra["context"], validate=True))
        assert context == {
            "hotwords": list(words),
            "chat": [],
            "ime_info": {"inputType": "default"},
            "trackingInfo": {},
        }
    else:
        assert "disable_user_words" not in extra
        assert "context" not in extra


def test_cold_reader_failure_recovers_on_next_utterance(dictionary, monkeypatch):
    cache, _, now, _ = dictionary
    read = p.read_snapshot

    def timeout(*args):
        raise subprocess.TimeoutExpired("reader", 1.5)

    monkeypatch.setattr(p, "read_snapshot", timeout)
    assert cache.current() == ()
    monkeypatch.setattr(p, "read_snapshot", read)
    now[0] = 0.5
    assert cache.current() == ()
    now[0] = 1
    assert cache.current() == ("初始",)
