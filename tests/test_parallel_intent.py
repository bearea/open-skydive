import threading

import pytest

from openskydive.server import parallel_intent as pi


@pytest.mark.parametrize("text,kind", [
    ("最小化微信", "app"),
    ("关机", "notice"),
    ("重启电脑", "notice"),
    ("删除文件", "notice"),
])
def test_all_branches_run_before_dispatch(monkeypatch, text, kind):
    gate = threading.Barrier(3, timeout=3)
    direct = pi.direct

    def rules(*args):
        gate.wait()
        return direct(*args)

    def model(*args):
        gate.wait()
        return None

    monkeypatch.setattr(pi, "direct", rules)
    monkeypatch.setattr(pi, "predict", model)
    monkeypatch.setattr(pi, "rank", model)
    _, actions = pi.resolve(text, {"微信": "WeChat"})
    assert not gate.broken
    assert [action.kind for action in actions] == [kind]


def test_model_failure_keeps_exact_command(monkeypatch):
    def unavailable(*args):
        raise RuntimeError("offline")

    monkeypatch.setattr(pi, "predict", unavailable)
    monkeypatch.setattr(pi, "rank", unavailable)
    source, actions = pi.resolve("打开微信", {"微信": "WeChat"})
    assert source == "Brain"
    assert actions == [pi.instant.Intent("open", text="WeChat")]
