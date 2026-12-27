from types import SimpleNamespace

import pytest

from openskydive import instant
from openskydive.server import local_planner as lp, parallel_intent as pi, spoken

NAMES = {"微信": "WeChat", "teams": "360Teams", "计算器": "Calculator", "新装应用": "Fresh", "燕讯": "csrcbstation"}


@pytest.mark.parametrize(
    "text, code, expected",
    [
        ("打开微信，计算器也一样", "开甲开乙", ['open "WeChat"', 'open "Calculator"']),
        ("收起微信，还有计算器", "藏甲藏乙", ['app "hide WeChat"', 'app "hide Calculator"']),
        ("微信和Teams都最小化", "缩甲缩乙", ['app "minimize WeChat"', 'app "minimize 360Teams"']),
        ("先打开微信，顺便把Teams收起来", "开甲藏乙", ['open "WeChat"', 'app "hide 360Teams"']),
        ("先打开微信，然后把它收起来", "开甲藏甲", ['open "WeChat"', 'app "hide WeChat"']),
        (
            "打开微信和Teams，然后都最小化",
            "开甲开乙缩甲缩乙",
            ['open "WeChat"', 'open "360Teams"', 'app "minimize WeChat"', 'app "minimize 360Teams"'],
        ),
        (
            "打开微信，最小化Teams，计算器也一样",
            "开甲缩乙缩丙",
            ['open "WeChat"', 'app "minimize 360Teams"', 'app "minimize Calculator"'],
        ),
        ("打开微信，不对，打开新装应用", "开乙", ['open "Fresh"']),
    ],
)
def test_spoken_plan_uses_bound_objects_and_order(monkeypatch, text, code, expected):
    monkeypatch.setattr(pi, "predict", lambda *_: code)
    monkeypatch.setattr(pi, "rank", lambda *_: [])
    source, steps = pi.resolve(text, NAMES)
    assert source == "Qwen3-0.6B Planner"
    assert [s for step in steps for s in instant.plan(step, 100, 100)] == expected


@pytest.mark.parametrize(
    "text, code",
    [
        ("打开微信和计算器", "开甲"),
        ("打开微信和计算器", "开乙开甲"),
        ("打开微信和计算器", "开甲开丙"),
        ("不要打开微信和计算器", "开甲开乙"),
        ("退出微信和计算器的账号", "退甲退乙"),
        ("打开微信和计算器", "开甲问乙"),
        ("打开微信和计算器", "开甲开乙开丙"),
    ],
)
def test_spoken_grounding_rejects_invalid_plans(text, code):
    assert lp.spoken_steps(text, NAMES, pi.inputs(text, NAMES), code) is None


def test_one_verb_is_predicted_once_per_group_and_no_cross_request_memory():
    calls = []
    model = object.__new__(lp.Planner)
    model.decoders = {"single": SimpleNamespace(predict=lambda phrase: calls.append(phrase) or "开甲")}
    assert model.plan("打开甲,乙也一样", ["打开甲", "乙也一样"]) == "开甲开乙"
    assert calls == ["打开甲"]
    assert spoken.phrases("乙也一样", ["乙也一样"]) is None


def test_chat_template_disables_thinking():
    model = object.__new__(lp.Planner)
    model.tokenizer = SimpleNamespace(apply_chat_template=lambda messages, **kwargs: kwargs)
    assert model.tokens([], True)["enable_thinking"] is False
    assert model.tokens([], False)["enable_thinking"] is False
