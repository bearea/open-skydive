"""Chinese requests for the Mac's current output level. No device access here."""
import re

_LEVEL = r"(?:(?:电脑|系统|扬声器|耳机|音乐|播放)的?)?(?:声音|音量)"
_NUMBER = r"(?:[0-9]{1,3}|一百|[一二三四五六七八九]?十[一二三四五六七八九]?|[零一二两三四五六七八九])"
_UP = r"调大|调高|提高|增大|加大|增加|升高|放大|开大|大|高|响|加"
_DOWN = r"调小|调低|降低|减小|减少|减低|放小|关小|小|低|轻|减"
_STEP = 6


def _number(raw):
    if raw.isascii():
        return int(raw)
    if raw == "一百":
        return 100
    digits = "零一二三四五六七八九"
    if "十" in raw:
        left, right = raw.split("十")
        return 10 * (digits.index(left) if left else 1) + digits.index(right)
    return digits.index(raw.replace("两", "二"))


def output_level(text: str, *, followup=False) -> str | None:
    """Return one bounded argument for the volume command. Match a whole clause."""
    s = text.removesuffix("吧")
    # These degree words affect how people phrase a level change, never the
    # number or its direction. Restrict normalization to this grammar.
    more = r"(?:稍微地|稍微|稍稍|稍|再|更加|更|略微|略)"
    s = re.sub(r"(调|放|开)得", r"\1", s)
    s = re.sub(rf"{more}{{1,4}}(?=调|放|开|大|小|高|低|轻|响|升|降|增|减|加|音量|声音)", "", s)
    s = re.sub(r"^(?:把|将)", "", s)
    if re.fullmatch(rf"(?:当前|现在)?{_LEVEL}(?:现在)?(?:是|有)?(?:多少|多大)[?]?", s):
        return "get"
    if re.fullmatch(rf"(?:(?:打开|开启|设为|设置为)?静音(?:模式)?|{_LEVEL}(?:设为|调成|调到)?静音|(?:关闭|关掉){_LEVEL}|{_LEVEL}(?:关闭|关掉))", s):
        return "mute"
    if re.fullmatch(rf"(?:(?:取消|关闭|解除|退出)静音(?:模式)?|(?:恢复|打开|开启){_LEVEL}|{_LEVEL}(?:打开|恢复))", s):
        return "unmute"
    if m := re.fullmatch(rf"{_LEVEL}(?:调节|设置|设定|调整|调|设|开|放|升|降)?(?:到|为|成|至)?(?:百分之)?({_NUMBER}|一半|最大|最低|最高|最小)%?", s):
        raw = m[1]
        values = {"一半": 50, "最大": 100, "最高": 100, "最小": 0, "最低": 0}
        level = values[raw] if raw in values else _number(raw)
        return str(level) if level <= 100 else None

    # Normalize both word orders, e.g. “调高音量” and “声音调高一点”.
    if m := re.fullmatch(rf"(?:调节|调整|再|放)?{_LEVEL}(.+)", s):
        request = m[1]
    elif m := re.fullmatch(rf"(?:再)?({_UP}|{_DOWN}){_LEVEL}(.*)", s):
        request = m[1] + m[2]
    elif m := re.fullmatch(r"(?:再)?(?:放|开|调)?(大|小)声(.*)", s):
        request = m[1] + m[2]
    elif followup and re.fullmatch(r"(?:调|放|开)?[大小高低响](?:一点点?|点|些)", s):
        request = s
    else:
        return None
    m = re.fullmatch(
        rf"(?:再)?(?:放|开)?({_UP}|{_DOWN})(?:声)?(?:一点点?|点儿?|一些|些|一下|一丢丢|"
        rf"(?:百分之)?({_NUMBER})(%|个?百分点|格|档)?)?", request)
    if not m:
        return None
    amount = _number(m[2]) if m[2] else _STEP
    if m[3] in ("格", "档"):
        amount *= _STEP
    if not 1 <= amount <= 100:
        return None
    return ("+" if re.fullmatch(_UP, m[1]) else "-") + str(amount)
