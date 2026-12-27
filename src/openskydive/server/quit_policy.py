"""An app quit needs explicit permission from the original user utterance."""

import re
import unicodedata
from collections import Counter

from .intent_router import pattern

DENIED = "未执行。退出应用请明确说“退出”加应用名，例如“退出微信”。"
# Match a complete request, independently of anything the model predicted.
# A literal sentinel stands for an installed application, never arbitrary text.
_TARGETS = r"@(?:(?:和|跟|还有|、|与|以及)@)*"
_APP = r"(?:(?:这个|这两个|这几个)?(?:应用程序|应用|程序|软件))?"
_PREFIX = r"(?:(?:我现在想|我想|我要|请|帮我|麻烦|帮忙|给我|现在|立即|马上|直接|先|一起|一并|顺手|也))*"
_DEGREE = r"(?:(?:给|完全|完整|彻底|整个儿?|全都|全部|都|一起|一并|也|现在|可以|帮我|帮忙|全))*"
_QUIT = re.compile(
    rf"{_PREFIX}(?:{_DEGREE}(?:退出|quit)(?:一下)?(?:正在运行的|正在用的|这个)?{_TARGETS}{_APP}"
    rf"|(?:把|将|从|让)?(?:正在运行的|正在用的)?{_TARGETS}{_APP}{_DEGREE}退出(?:运行|去|一下)?)"
    r"(?:了|吧|呗|啊)*"
)
_SPLIT = re.compile(r"(?:[,;。]|再(?!次)|然后|之后|接着|顺便|顺手|顺带|并且|最后|同时|另外)+")
_AMBIGUOUS = re.compile(
    r"别|不要|不用|不必|不对|没有|没让|取消|算了|说错|改成|还是|如果|假如|能否|是否|怎么|如何|[?吗]"
)


def explicit_quits(text, names):
    allowed = Counter()
    if not names or not text or "@" in text or len(text) > 240:
        return allowed
    s = "".join(unicodedata.normalize("NFKC", text).lower().split()).strip("。.! ")
    if "@" in s:
        return allowed
    apps = []

    def replace(m):
        apps.append(names[m[0]])
        return "@"

    masked = pattern(tuple(names)).sub(replace, s)
    if _AMBIGUOUS.search(masked.replace("取消隐藏", "")):
        return allowed
    # Dictation may omit the pause between two complete commands. Keep
    # the next verb and object together, never share an implicit quit.
    masked = re.sub(r"(?<=@)(?=(?:打开|启动|隐藏|收起|关闭|最小化|切换到|退出)@)", ",", masked)
    offset = 0
    previous = None
    for clause in _SPLIT.split(masked):
        targets = apps[offset : offset + clause.count("@")]
        offset += len(targets)
        if not targets and previous and clause in ("退出程序", "退出应用", "退出软件"):
            clause = "退出@"
            targets = [previous]
        if not targets and previous and clause.count("它") == 1:
            clause = clause.replace("它", "@")
            targets = [previous]
        if _QUIT.fullmatch(clause):
            allowed.update(targets)
        previous = targets[0] if len(targets) == 1 else None
    return allowed


def permits_plan(text, names, steps):
    requested = Counter(step.text[5:] for step in steps if step.kind == "app" and step.text.startswith("quit "))
    return not requested or requested <= explicit_quits(text, names)


def untargeted_quit(cmd, held):
    if cmd.verb not in ("press", "hold"):
        return False
    keys = set(cmd.args.get("keys", ())) | set(held)
    if cmd.verb == "hold":
        keys.add(cmd.args["key"])
    return "q" in keys and bool(keys & {"cmd", "rightcmd"})
