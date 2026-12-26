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


def test_restore_does_not_fall_back_to_activation(monkeypatch):
    guess = pi.ir.Prediction("activate", "WeChat", 0.99, 0.20)
    monkeypatch.setattr(pi, "predict", lambda *_: "")
    monkeypatch.setattr(pi, "rank", lambda *_: [guess])
    assert pi.resolve("微信还原回来吧", {"微信": "WeChat"}) is None


def test_fallback_uses_existing_ranking(monkeypatch):
    guess = pi.ir.Prediction("open", "WeChat", 0.99, 0.20)
    monkeypatch.setattr(pi, "predict", lambda *_: "")
    monkeypatch.setattr(pi, "rank", lambda *_: [guess])
    monkeypatch.setattr(pi.ir, "router", lambda: pytest.fail("unexpected second ranking"))
    assert pi.resolve("请帮忙运行微信吧", {"微信": "WeChat"}) == (
        "BGE", [pi.instant.Intent("open", text="WeChat")]
    )


@pytest.mark.parametrize("join", ["，然后", "同时", " ", "", "。", "，"])
def test_playback_and_indexed_page(monkeypatch, join):
    from types import SimpleNamespace
    from openskydive.server import site_index

    names = {"qq音乐": "QQMusic", "音乐": "QQMusic"}
    page = SimpleNamespace(url="https://example.org/watch")
    monkeypatch.setattr(site_index, "index", lambda _: SimpleNamespace(read=lambda: [page]))
    monkeypatch.setattr(site_index, "page_for", lambda q, pages: pages[0] if q == "视频中心" else None)
    monkeypatch.setattr(pi, "predict", lambda *_: "")
    monkeypatch.setattr(pi, "rank", lambda *_: [])
    _, steps = pi.resolve(f"放音乐{join}打开视频中心。", names)
    assert [(step.kind, step.text) for step in steps] == [
        ("app", "play QQMusic"), ("website", page.url)
    ]


def test_mixed_playback_and_app_use_distinct_tools():
    names = {"qq音乐": "QQMusic", "音乐": "QQMusic", "微信": "WeChat"}
    _, steps = pi.lp.resolve("放音乐然后打开微信", names)
    assert [(step.kind, step.text) for step in steps] == [("app", "play QQMusic"), ("open", "WeChat")]


@pytest.mark.parametrize("text,verb", [
    ("关闭燕讯", "hide"), ("关掉燕讯窗口", "hide"), ("隐藏燕讯", "hide"),
    ("收起燕讯的窗口", "hide"), ("最小化燕讯", "hide"), ("退出燕讯", "quit"),
    ("恢复燕讯", "restore"),
])
def test_yanxun_window_policy(text, verb):
    intent = pi.instant.app_action(text, {"燕讯": "csrcbstation"})
    assert pi.instant.window_policy(intent).text == f"{verb} csrcbstation"
    other = pi.instant.Intent("app", text="close DingTalk")
    assert pi.instant.window_policy(other) == other
