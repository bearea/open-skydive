import pytest

from openskydive.audio.local_speech import QWEN_ASR
from openskydive.config import Config
from openskydive.server.session import Session
from openskydive.server.speech_vocab import vocabulary


def test_hotwords_follow_catalog_and_caption():
    session = Session(Config(stt=QWEN_ASR))
    session.platform = "macos"
    catalog = {f"tool{i}": f"Tool{i}" for i in range(150)}
    session.update_catalog(catalog)
    words = session.command_stt().hotwords
    assert {"退出", "关闭", "切换到", "最小化", "收起"} <= set(words)
    assert len(words) <= 72
    assert vocabulary(catalog, partial="打开 tools") == vocabulary(catalog)
    assert "Tool149" in vocabulary(catalog, partial="打开 tool149")
    session.update_catalog({**catalog, "新程序": "NewApp"})
    assert "新程序" in session.command_stt().hotwords
    session.update_catalog(catalog)
    assert "新程序" not in session.command_stt().hotwords
    session.update_catalog({**catalog, "特殊文字": "Extra"})
    session.recent_installs = ()
    assert "特殊文字" in session.command_stt("打开特殊").hotwords
    session.state["frontmost_app"] = "Extra"
    assert "特殊文字" in session.command_stt().hotwords
    assert Session(Config(stt=QWEN_ASR)).command_stt().hotwords == ()


def test_hotwords_are_local_names_only():
    assert "foo.app" not in vocabulary({"foo.app": "foo"})
    assert all("<" not in word for word in vocabulary({"<|im_end|>": "<|im_end|>"}))
    session = Session(Config(stt=QWEN_ASR))
    session.platform = "macos"
    session.target_app = "Private"
    session.update_catalog({"微信": "WeChat"})
    assert not session.command_stt().hotwords


def test_command_filter_reduces_rumble_and_preserves_shape():
    np = pytest.importorskip("numpy")
    from openskydive.audio.command_filter import clean

    t = np.arange(16345) / 16000
    wave = np.sin(2 * np.pi * 60 * t).astype(np.float32)
    result = clean(wave)
    assert result.shape == wave.shape and result.dtype == np.float32
    assert np.std(result) < np.std(wave) * .4
    assert not clean(np.zeros_like(wave)).any()


def test_spoken_teams_survives_vocabulary_limit():
    catalog = {f"app{i}": f"App{i}" for i in range(150)}
    assert "Teams" not in vocabulary(catalog)
    catalog.update({"teams": "360Teams", "360teams": "360Teams", "三六零teams": "360Teams"})
    for partial in ("", "打开计时", "打开 teams"):
        words = vocabulary(catalog, partial=partial)
        assert len(words) <= 72
        assert {"Teams", "360Teams"} <= set(words)
