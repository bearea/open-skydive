"""Bind verbs to app slots within one utterance. No state survives a request."""

import re
from typing import NamedTuple

SLOTS = "甲乙丙丁"
REF = re.compile(f"[{SLOTS}]")
REVISION = re.compile(r"不对|说错了?|改成|改为|我说的是|我是说|换成|算了|还是|更正|啊不|哦不")
SHARED = re.compile(
    r"也|还有|一起|顺[便带手]|一[块并]|都|同样|照样|照做|这么|跟|[和、及]|它们|后一个|第一个|前一个|同时|两个|三个"
)
SEPARATORS = re.compile(
    r"(?:[,;]|然后|接着|接下来|之后|以后|再(?!次)|完了|随后|顺便|顺带|顺手|跟着|并且|最后|另外|完事儿|同时(?=把|将))+"
)
# These spans preserve the speaker's verb for Qwen. They do not select a tool.
VERB = re.compile(
    r"最小化|取消隐藏|重新显示|还原|恢复|退出|启动|运行|打开|开启|开起来|关掉|关闭|关上|隐藏|收起来|收起"
    r"|切换到?|切回|切到|回到|放到?后台|放一边|藏起来|藏到后台|缩到(?:程序坞|dock)|退出来|退了|躲一躲"
    r"|躲一下|收一收|我想用|我要用|开|关|藏|退|收|用"
)
JOIN = re.compile(
    r"(?:(?:然后|随后|接着|再(?!次)|接下来|顺便|顺手|之后|以后|完了|同时|跟着|并且|并|最后|另外|完事儿|[,;])+"
    rf"|(?<=[{SLOTS}])后(?!台)|(?<=打开)后)"
)
NEXT_VERB = r"切换|切回|切到|收起|最小化|打开|启动|退出|关掉|关闭|隐藏|还原|恢复|开一下|开启"
BOUNDARY = re.compile(rf"(?<=[{SLOTS}])(?=(?:把|将)?(?:{NEXT_VERB})|把[{SLOTS}])|(?<=起来)(?={NEXT_VERB})")
LIST = re.compile(rf"[{SLOTS}](?:(?:和|跟|、|还有|与|以及)[{SLOTS}])+")
CUE = re.compile(NEXT_VERB + "|开|关|藏|缩|切|退|收")


class Phrase(NamedTuple):
    text: str
    slots: str


def _wording(verb):
    if verb in ("收", "藏"):
        return f"把甲{verb}起来"
    if verb in (
        "退出来",
        "退了",
        "躲一躲",
        "躲一下",
        "收一收",
        "放一边",
        "缩到程序坞",
        "缩到dock",
        "放后台",
        "放到后台",
        "藏到后台",
        "开起来",
    ):
        return "把甲" + verb
    return verb + "甲"


def _shared(mask):
    groups = []
    last = pending = ""
    for part in SEPARATORS.split(mask):
        if not part:
            continue
        slots = "".join(REF.findall(part))
        if not slots and last:
            if re.search("它们|都|一起|全部", part):
                slots = last
            elif re.search("后一个|后者|第二个|它", part):
                slots = last[-1]
            elif re.search("前一个|第一个|前者", part):
                slots = last[0]
        if not slots:
            if part in ("对了", "哦", "嗯", "还有", "顺便", "顺带"):
                continue
            return []
        verbs = VERB.findall(part)
        if len(verbs) > 1:
            return []
        if not verbs:
            if not groups:
                pending += slots
                continue
            if not re.search("也|同样|照样|都|一样|还有|一起|一块|照做|这么", part):
                return []
            verb = groups[-1][0]
        else:
            if len(slots) > 1 and not re.search("还有|和|跟|、|以及|都|一起|同时|它们|一[并块]", part):
                return []
            verb = verbs[0]
        slots, pending = pending + slots, ""
        if groups and groups[-1][0] == verb:
            slots = groups.pop()[1] + slots
        groups.append((verb, slots))
        last = slots
    if pending:
        return []
    return [Phrase(_wording(verb), slots) for verb, slots in groups]


def _parts(text):
    for phrase in JOIN.split(text):
        start = 0
        for match in BOUNDARY.finditer(phrase):
            before = phrase[start : match.start()]
            if REF.search(before) and CUE.search(before):
                yield before
                start = match.start()
        if phrase[start:]:
            yield phrase[start:]


def _sequence(text):
    revisions = REVISION.split(text)
    if len(revisions) > 1 and REF.search(revisions[0]):
        before, after = revisions[0].strip(",;哦啊"), revisions[-1].strip(",;")
        if not after:
            return []
        if not REF.search(after):
            text = after + REF.findall(before)[-1]
        elif not CUE.search(after):
            text = REF.sub(REF.findall(after)[-1], before)
        else:
            text = after
    result = []
    last = ""
    for part in _parts(text):
        if last:
            part = re.sub("它|刚才那个", last, part)
        slots = "".join(REF.findall(part))
        if not slots:
            if not last or not (CUE.search(part) or "放到后台" in part) or re.search(r"打开|启动", part):
                # A new named destination must not become a second launch of the last app.
                return []
            slots = last
            part += last
        if len(slots) > 1:
            part = LIST.sub("甲", part)
            if len(REF.findall(part)) != 1:
                return []
            part = re.sub("一起|同时|都", "", part)
        result.append(Phrase(REF.sub("甲", part), slots))
        last = slots[-1]
    return result


def phrases(mask, clauses):
    """None keeps ordinary planning. Empty means no reliable structural binding."""
    count = len(REF.findall(mask))
    revision = REVISION.search(mask)
    if count >= 2 and SHARED.search(mask) and not revision:
        groups = _shared(mask)
        if groups:
            return groups
    if len(clauses) > 1 and not revision and all(REF.findall(c) == [s] for c, s in zip(clauses, SLOTS)):
        return None
    if count <= 1 and not re.search("它|然后|接着|顺便|并且|随后|之后|[,;]", mask):
        return None
    return _sequence(mask)
