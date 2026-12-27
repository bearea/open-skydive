"""Instant commands: a small command grammar matched before any model call.

    open <app or folder>       -> open "<name>"
    scroll up|down [N]         -> scroll X Y 0 DY   (N notches of 3 lines, default 3)
    scroll down a [full] page | page down | scroll up 2 pages | half a page
                               -> scroll X Y 0 DY   (a page is 85% of the frame height)
    next tab | previous tab    -> press control+tab | press control+shift+tab
    zoom in | zoom out         -> press cmd+= | press cmd+-   (ctrl on Windows and Linux)
    press <key chord>          -> press <chord>
    click | double click | right click   -> at the pointer
    type <text>                -> type "<text>"
    again | a little more      -> within 15 s of a scroll: the same scroll
                                  (a little more: half of it)
    another page | one more page -> the same scroll again within 15 s, else one page down

A match becomes ordinary command lines. The session runs them through the
safety gate and its mode (dry-run, background, drive) exactly like lines a
model wrote. Anything else, including a phrase that only looks like one of
these ("open the settings and turn on dark mode", "type a reply to Anna"),
returns None and goes to the model as before. No model, network or key is
needed for a match.
"""

from __future__ import annotations

import math
import re
import unicodedata
from dataclasses import dataclass

from .act.keys import parse_combo
from .platforms import resolve_platform
from .volume import output_level
from .commands import MAX_TYPE_CHARS, quote

REPEAT_WINDOW_S = 15.0
NOTCH_PX = 120  # one scroll notch: 3 lines of 40 px in screenshot space
DEFAULT_NOTCHES = 3
MAX_NOTCHES = 30
MAX_OPEN_CHARS = 60
PAGE_FRACTION = 0.85  # a page: this much of the frame height, so a little context stays
MAX_PAGES = 10

# Words that make a phrase a task for the model rather than an instant command.
_TASKY = re.compile(
    r"\b(and|then|in|into|on|onto|to|with|for|from|at|about|after|before|until|so|that|which|if)\b|[,;:!?]", re.I
)
_ARTICLE = re.compile(r"^(a|an|the|my|some|this|that|new)\b", re.I)
_OPEN_NAME = re.compile(r"^[\w .'&+~/-]+$")
_POLITE = re.compile(r"^(?:please\s+|hey\s+openskydive[,\s]+|openskydive[,\s]+|can you\s+|could you\s+)+", re.I)
# Only complete, single-step requests qualify. Leave destinations to the planner.
_MAC_BROWSER = re.compile(
    r"(?:请|麻烦)?(?:帮我|给我)?(?:(?P<ba>把)|(?:打开|启动|切换到)(?:一下)?)"
    r"(?P<name>浏览器|谷歌浏览器|谷歌Chrome浏览器|(?:Google)?Chrome(?:浏览器)?|苹果浏览器|Safari(?:浏览器)?)"
    r"(?(ba)打开)[。！]*",
    re.I,
)
_SCROLL = re.compile(
    r"^scroll\s+(up|down)(?:\s+(?:by\s+)?(\d{1,3})(?:\s+(?:times|notches|steps|lines))?|\s+(a\s+(?:little\s+)?bit|a\s+little|a\s+lot|more))?$",
    re.I,
)
_NUM = {"a": 1, "one": 1, "1": 1, "two": 2, "three": 3, "four": 4, "five": 5}
_PAGE_SCROLL = re.compile(
    r"^(?:scroll|go|move)\s+(up|down)\s+(?:by\s+)?"
    r"(?:(half)\s+(?:a\s+|of\s+a\s+)?|(a|one|two|three|four|five|\d{1,2})\s+(?:full\s+|whole\s+|entire\s+)?)"
    r"(?:page|screen)s?$",
    re.I,
)
_PAGE_KEY = re.compile(r"^page\s+(up|down)$", re.I)
_ANOTHER_PAGE = re.compile(r"^(?:another|one\s+more|next)\s+(?:full\s+)?(?:page|screen)$|^another(?:\s+one)?$", re.I)
_TAB = re.compile(r"^(?:(?:go|switch)\s+to\s+)?(?:the\s+)?(next|previous|prev)\s+tab$", re.I)
_ZOOM = re.compile(r"^zoom\s+(in|out)$", re.I)
_CLICK = re.compile(r"^(double[\s-]?click|right[\s-]?click|click)(?:\s+(?:here|there|it|that))?$", re.I)
_REPEAT = re.compile(
    r"^(?:(again|once\s+more|one\s+more\s+time|keep\s+going|keep\s+scrolling|scroll\s+more|more)"
    r"|((?:a\s+)?(?:little|tiny|bit|wee)(?:\s+bit)?\s+more))$",
    re.I,
)


class InstantError(ValueError):
    """A matched command that cannot run here; the message is for the user."""


@dataclass(frozen=True)
class Intent:
    kind: str  # open | scroll | press | click | type | repeat
    text: str = ""  # open: the name; type: the text
    keys: tuple[str, ...] = ()
    dx: int = 0
    dy: int = 0
    button: str = "left"
    count: int = 1
    scale: float = 1.0  # repeat: 1 = again, 0.5 = a little more
    pages: float = 0.0  # scroll: signed pages (down > 0); plan() turns it into pixels of the frame
    source: str = ""  # local semantic preview provenance


def _clean(text: str) -> str:
    s = text.strip().replace("’", "'")
    s = _POLITE.sub("", s)
    s = re.sub(r",?\s+please[.!]*$", "", s, flags=re.I)
    return s.rstrip(" .!").strip()


def _quoted(s: str) -> str | None:
    s = s.strip()
    if len(s) >= 2 and s[0] == s[-1] and s[0] in "\"'“":
        return s[1:-1]
    if len(s) >= 2 and s[0] == "“" and s[-1] == "”":
        return s[1:-1]
    return None


# Two unsigned operands only. Do not turn a partial match or arbitrary input into keys.
_CALCULATE = re.compile(
    r"(?:请|麻烦)?(?:帮我|给我)?(?:打开|使用|用|启动)?(?:计算器|计算机|calculator)"
    r"[,，]?(?:帮我)?(?:计算一下|计算|算一下|算算|算|求一下)?[:：]?"
    r"([0-9]{1,12}(?:\.[0-9]{1,6})?)(乘以|乘|除以|加上|加|减去|减|[+*/×÷x-])"
    r"([0-9]{1,12}(?:\.[0-9]{1,6})?)(?:等于多少|是多少|=)?[。!?？]*",
    re.I,
)


def calculator(text: str) -> Intent | None:
    match = _CALCULATE.fullmatch("".join(unicodedata.normalize("NFKC", text).split()))
    if not match:
        return None
    left, op, right = match.groups()
    op = {"乘以": "*", "乘": "*", "×": "*", "x": "*", "除以": "/", "÷": "/",
          "加": "+", "加上": "+", "减": "-", "减去": "-"}.get(op.lower(), op)
    return Intent("calculate", text=left + op + right)


def calculation_answer(expression: str) -> str:
    import operator
    from decimal import Decimal, localcontext

    left, op, right = re.split(r"([+*/-])", expression)
    if op == "/" and Decimal(right) == 0:
        return "除数不能为零"
    with localcontext() as ctx:
        ctx.prec = 40
        result = {"+": operator.add, "-": operator.sub, "*": operator.mul, "/": operator.truediv}[op](
            Decimal(left), Decimal(right)
        )
        return f"{expression} = {result.normalize():f}"


_MAC_LAUNCH = re.compile(
    r"(?:请|麻烦)?(?:帮我|给我)?(?:(?P<ba>把)|(?:打开|启动|切换到|切到)(?:一下)?)"
    r"(?P<app>.+?)(?(ba)打开)[。！]*"
)


# An explicit request to see a named app needs a foreground window, even
# in Background. Longer requests about a site or content still go to the router.
VIEW_APP = re.compile(r"(?:我想|让我)?(?:去)?(?:看一看|看看|查看|看下|看)(?:一下)?(?:我的)?(.+?)(?:吧|呢|吗)?")


_ACTIONS = {
    "关闭": "close", "关掉": "close", "关上": "close", "关了": "close", "关": "close", "退出": "quit",
    "隐藏": "hide", "最小化": "minimize", "缩小到程序坞": "minimize",
    "恢复": "restore", "还原": "restore", "显示": "restore", "取消隐藏": "restore",
    "切换": "activate", "切换到": "activate", "转到": "activate", "调出": "activate", "切到": "activate", "激活": "activate", "置前": "activate",
    "切到前台": "activate", "切换到前台": "activate", "调到前台": "activate", "唤起": "activate",
    "藏起来": "hide", "隐藏起来": "hide", "收起": "hide", "收起来": "hide", "最小化到程序坞": "minimize",
}
_ACTION = "|".join(sorted(_ACTIONS, key=len, reverse=True))


_TRACK_PREFIX = r"(?:(?:播放|放|播|切换|切|跳|换|听)(?:一下)?(?:到)?|来)?"
_TRACK_SUFFIX = r"(?:一|1)?(?:首|曲)(?:歌曲|歌|音乐)?"


_MEDIA = {
    "pause": r"停止播放|暂停播放|暂停|停止|停一下|停下来|停掉|停了|先停一下",
    "play": r"继续播放|恢复播放|开始播放|重新播放|播放|放|继续放|接着放|接着播放|放起来|继续听|听",
    "next_track": rf"{_TRACK_PREFIX}下{_TRACK_SUFFIX}|换(?:一|1)?首(?:歌)?|切歌",
    "previous_track": rf"(?:切?回到?|{_TRACK_PREFIX})上{_TRACK_SUFFIX}",
}


def _media_action(text, names):
    """Only accept complete transport requests. Never interpret a song title as a command."""
    text = text.removesuffix("吧")
    default = names.get("qq音乐") or names.get("qqmusic")
    # Bare music is playback. A named app or a window retains Cmd-W.
    stop = r"(?:关掉|关闭|关上|关了|关)(?:一下)?"
    audio = r"(?:正在播放的|当前的)?(?:音乐|歌|歌曲|音乐播放)"
    if re.fullmatch(rf"(?:(?:{stop}|(?:暂停|停止)(?:播放)?){audio}|(?:把|将)?{audio}{stop})", text):
        player = names.get("音乐") or default
        return Intent("app", text=f"pause {player}") if player else None
    for action, pattern in _MEDIA.items():
        verb = rf"(?:{pattern})(?:一下)?"
        if re.fullmatch(verb, text) and text not in {"放", "听", "停止", "停了", "停一下", "暂停"}:
            return Intent("app", text=f"{action} {default}") if default else None
        for expr in (rf"(?:把|将|用|让)?(.+?),?(?:的)?{verb}", rf"{verb}(.+)"):
            if m := re.fullmatch(expr, text):
                target = names.get(m[1])
                if target:
                    return Intent("app", text=f"{action} {target}")
    if re.fullmatch(r"(?:我想)?(?:放|播放|来|听|继续放|继续听|接着放|继续播放)(?:点|一首|首|一段|一下)?(?:歌|音乐|歌曲)", text):
        return Intent("app", text=f"play {default}") if default else None
    if m := re.fullmatch(r"(?:用|让|在)?(.+?),?(?:放首歌|放歌|播放音乐|播放歌曲|放音乐|继续放歌|暂停音乐|停止音乐)", text):
        target = names.get(m[1])
        if target and re.search("音乐|音樂|music|spotify|酷狗|酷我|汽水|千千|虾米|播放器", m[1] + target, re.I):
            action = "pause" if text.endswith(("暂停音乐", "停止音乐")) else "play"
            return Intent("app", text=f"{action} {target}")
    return None


def window_policy(intent: Intent) -> Intent:
    """Keep the displayed plan and the Mac's Yanxun shortcut policy in sync."""
    action, _, target = intent.text.partition(" ")
    if intent.kind == "app" and target.casefold() == "csrcbstation" and action in {"close", "minimize"}:
        return Intent("app", text=f"hide {target}")
    return intent


# At the beginning of a request 再 is a modifier. Between completed actions
# it remains a separator. Never strip words from an app name or typed text.
_REPEAT_PREFIX = re.compile(
    r"^(?:(?:请|麻烦|你|帮忙|帮我|给我)\s*){0,3}"
    r"(?:(?:再一次|再来一次|再次|再)\s*(?:[,，]\s*)?){1,3}"
    r"(?=请|帮我|给我|把|将|打开|开|启动|看|切|换|跳|播|放|来|听|上[一首曲]|下[一首曲]|"
    r"停止|暂停|继续|恢复|静音|取消|隐藏|收起|关闭|关掉|退出|最小化|还原|显示|调高|调低|"
    r"音量|声音|大声|小声|滚动|点击|按下|浏览器)"
)


def normalize_modifiers(text: str) -> str:
    if len(text) > 240 or len(text.splitlines()) != 1:
        return text
    return _REPEAT_PREFIX.sub("", text.strip())


def app_action(text: str, names: dict[str, str]) -> Intent | None:
    if not names or len(text) > 240 or len(text.splitlines()) != 1:
        return None
    s = unicodedata.normalize("NFKC", text).lower().strip().rstrip("。.! ")
    compact = normalize_modifiers("".join(s.split()))
    compact = re.sub(r"^(?:请|麻烦)?(?:帮我|给我|帮忙)?", "", compact)
    if level := output_level(compact):
        return Intent("app", text=f"volume {level}")
    if media := _media_action(compact, names):
        return media
    if (view := VIEW_APP.fullmatch(compact)) and (target := names.get(view[1])):
        return Intent("app", text=f"activate {target}")
    if m := re.fullmatch(rf"({_ACTION})(?:一下)?(.+)", compact):
        action, name = _ACTIONS[m[1]], m[2]
    elif m := re.fullmatch(rf"(?:把|将)?(.+?)({_ACTION})", compact):
        action, name = _ACTIONS[m[2]], m[1]
    elif m := re.fullmatch(r"(close|quit|hide|minimize|restore|activate|switch to)\s+(.+)", s):
        action, name = ("activate" if m[1] == "switch to" else m[1]), "".join(m[2].split())
    else:
        return None
    # Dictation can insert a sentence boundary between the verb and the app.
    # Still require the entire remainder to match a single installed name.
    name = name.lstrip("。.,")
    target = names.get(name)
    if not target and action in ("close", "minimize", "restore", "hide"):
        target = names.get(re.sub(r"的?窗口$", "", name))
    if not target and action == "minimize" and re.sub(r"的?窗口$", "", name) == "codex":
        # Never turn closing or quitting Codex into quitting its host.
        target = names.get("chatgptcodex")
    return Intent("app", text=f"{action} {target}") if target else None


def installed_app(text: str, names: dict[str, str]) -> str | None:
    """Match the complete spoken target against the local Mac's catalog."""
    if not names:
        return None
    normalized = unicodedata.normalize("NFKC", normalize_modifiers(text)).lower().rstrip("。.! ")
    zh = _MAC_LAUNCH.fullmatch("".join(normalized.split()))
    if zh:
        target = zh["app"]
    else:
        en = re.fullmatch(r"(?:open|launch|switch to)\s+(?:(?:my|the)\s+)?(.+)", normalized)
        if not en:
            return None
        target = "".join(en[1].split())
    return names.get(target)


def match(
    text: str,
    *,
    last_scroll: tuple[float, int, int] | None = None,
    now: float | None = None,
    platform: str | None = None,
    app_names: dict[str, str] | None = None,
) -> Intent | None:
    """The instant command `text` asks for, or None (send it to the model).

    `last_scroll` is (time, dx, dy) of the last scroll that ran in this
    session; "again" and "a little more" match only within 15 s of it.
    `platform` (session.create; None: the brain's own OS): zoom uses ctrl off macOS.
    """
    if not isinstance(text, str) or "\n" in text.strip() or len(text) > MAX_TYPE_CHARS + 16:
        return None
    s = _clean(text)
    if not s:
        return None
    if resolve_platform(platform) == "macos":
        if app_names and (app := installed_app(s, app_names)):
            return Intent("open", text=app)
        browser = _MAC_BROWSER.fullmatch(re.sub(r"\s+", "", s))
        if browser:
            name = browser["name"].lower()
            return Intent("open", text="Safari" if name.startswith(("苹果", "safari")) else "Google Chrome")
        if re.fullmatch(r"open\s+(?:(?:the|my|a)\s+)?(?:browser|(?:google\s+)?chrome(?:\s+browser)?)", s, re.I):
            return Intent("open", text="Google Chrome")
    low = s.lower()
    verb, _, rest = s.partition(" ")
    verb = verb.lower()
    rest = rest.strip()

    if verb == "type" and rest:
        q = _quoted(rest)
        if q is not None:
            body = q
        else:
            # Unquoted: literal text only when it does not read like a task
            # ("type a reply to Anna" goes to the model; quote it to type it).
            body = rest
            if _ARTICLE.match(body) or _TASKY.search(body):
                return None
        if not body or len(body) > MAX_TYPE_CHARS or "\n" in body or not body.isprintable():
            return None
        return Intent("type", text=body)

    if verb == "open" and rest:
        name = re.sub(r"^(the|my)\s+", "", rest, flags=re.I).strip()
        name = re.sub(r"\s+(app|application)$", "", name, flags=re.I).strip()
        name = re.sub(r"\s+folder$", "", name, flags=re.I).strip()
        if (
            not name
            or len(name) > MAX_OPEN_CHARS
            or len(name.split()) > 4
            or not _OPEN_NAME.match(name)
            or _ARTICLE.match(name)
            or _TASKY.search(name)
            or name.lower() in {"tab", "window", "it", "this", "that", "up", "a new tab", "new tab"}
        ):
            return None
        return Intent("open", text=name)

    m = _SCROLL.match(low)
    if m:
        sign = 1 if m.group(1) == "down" else -1
        notches = DEFAULT_NOTCHES
        if m.group(2):
            notches = int(m.group(2))
            if not 1 <= notches <= MAX_NOTCHES:
                return None
        elif m.group(3):
            word = m.group(3)
            notches = 8 if "lot" in word else DEFAULT_NOTCHES if word == "more" else 1
        return Intent("scroll", dy=sign * notches * NOTCH_PX)

    m = _PAGE_SCROLL.match(low)
    if m:
        sign = 1 if m.group(1) == "down" else -1
        if m.group(2):
            return Intent("scroll", pages=sign * 0.5)
        n = _NUM.get(m.group(3)) or int(m.group(3))
        if not 1 <= n <= MAX_PAGES:
            return None
        return Intent("scroll", pages=float(sign * n))

    m = _PAGE_KEY.match(low)
    if m:
        return Intent("scroll", pages=1.0 if m.group(1) == "down" else -1.0)

    if _ANOTHER_PAGE.match(low):
        if last_scroll is not None and now is not None:
            t, dx, dy = last_scroll
            if 0 <= now - t <= REPEAT_WINDOW_S and (dx or dy):
                return Intent("repeat", dx=dx, dy=dy)
        if low.startswith("another") and "page" not in low and "screen" not in low:
            return None  # a bare "another" means nothing without a scroll just before
        return Intent("scroll", pages=1.0)

    m = _TAB.match(low)
    if m:
        keys = ("control", "tab") if m.group(1) == "next" else ("control", "shift", "tab")
        return Intent("press", keys=keys)

    m = _ZOOM.match(low)
    if m:
        shortcut = "cmd" if resolve_platform(platform) == "macos" else "control"  # ctrl on Windows and Linux
        return Intent("press", keys=(shortcut, "=") if m.group(1) == "in" else (shortcut, "-"))

    if verb == "press" and rest:
        chord = re.sub(r"^(the\s+)", "", rest, flags=re.I)
        chord = re.sub(r"\s+(key|keys)$", "", chord, flags=re.I).strip()
        if m_plus := re.search(r"\+\s*\+$", chord):
            stem = chord[: m_plus.start()].replace("+", " ").split()
            words = [*stem, "+"] if stem else []
        elif chord.endswith("+"):
            words = []
        else:
            words = chord.replace("+", " ").split()
        if not words or len(words) > 5:
            return None
        keys = parse_combo("+".join(words))
        if keys is None:
            return None
        return Intent("press", keys=tuple(keys))

    m = _CLICK.match(low)
    if m:
        word = m.group(1).replace("-", "").replace(" ", "")
        if word == "doubleclick":
            return Intent("click", count=2)
        if word == "rightclick":
            return Intent("click", button="right")
        return Intent("click")

    m = _REPEAT.match(low)
    if m and last_scroll is not None and now is not None:
        t, dx, dy = last_scroll
        if 0 <= now - t <= REPEAT_WINDOW_S and (dx or dy):
            return Intent("repeat", dx=dx, dy=dy, scale=0.5 if m.group(2) else 1.0)
    return None


def _scaled(v: int, k: float) -> int:
    """`v` times `k`, at least one 40 px line, same direction."""
    if not v:
        return 0
    return int(math.copysign(max(40, round(abs(v) * k)), v))


def plan(intent: Intent, width: int, height: int, pointer: tuple[int, int] | None = None) -> list[str]:
    """Command lines for `intent` on a frame of `width` x `height` pixels.

    `pointer` is the user's pointer in that frame's pixels, or None when it
    is unknown or outside the frame. Scrolls land at the pointer when known
    (the pointer then does not jump), else at the frame centre. A click
    needs the pointer.
    """
    if width <= 0 or height <= 0:
        raise InstantError("no screen frame yet")
    if pointer is not None and not (0 <= pointer[0] < width and 0 <= pointer[1] < height):
        pointer = None
    x, y = pointer if pointer is not None else (width // 2, height // 2)
    k = intent.kind
    if k == "app":
        return ["app " + quote(intent.text)]
    if k == "notice":
        return ["say " + quote(intent.text)]
    if k == "scroll":
        dy = intent.dy
        if intent.pages:
            dy = int(math.copysign(max(NOTCH_PX, round(abs(intent.pages) * height * PAGE_FRACTION)), intent.pages))
        return [f"scroll {x} {y} {intent.dx} {dy}"]
    if k == "repeat":
        return [f"scroll {x} {y} {_scaled(intent.dx, intent.scale)} {_scaled(intent.dy, intent.scale)}"]
    if k == "press":
        return ["press " + "+".join(intent.keys)]
    if k == "type":
        return ["type " + quote(intent.text)]
    if k == "calculate":
        keys = {"+": "shift+=", "*": "shift+8"}
        return ['open "Calculator"', "press escape", *("press " + keys.get(c, c) for c in intent.text), "press return"]
    if k in ("open", "website"):
        return ["open " + quote(intent.text)]
    if k == "click":
        if pointer is None:
            raise InstantError(
                "Point at what to click, then hold the talk keys and say “click”: "
                "the pointer is not over the screen OpenSkydive sees."
            )
        if intent.count == 2:
            return [f"double {x} {y}"]
        return [f"click {x} {y}" + (" right" if intent.button == "right" else "")]
    raise InstantError(f"unknown instant command {k!r}")


def pointer_in_frame(gx: float, gy: float, frame, displays: dict) -> tuple[int, int] | None:
    """Global Quartz point -> pixels of `frame`, or None when outside it.

    A cropped frame (target-app capture) carries `region` [x, y, w, h] in
    global points; a whole-display frame maps through its display's origin
    and size from `session.create`.
    """
    if not (isinstance(gx, (int, float)) and isinstance(gy, (int, float)) and math.isfinite(gx) and math.isfinite(gy)):
        return None
    region = frame.meta.get("region")
    if isinstance(region, list) and len(region) == 4 and all(isinstance(v, (int, float)) for v in region):
        ox, oy, w_pt, h_pt = region
    else:
        d = displays.get(frame.meta.get("display"))
        if not d:
            return None
        try:
            ox, oy = float(d["origin"][0]), float(d["origin"][1])
            w_pt, h_pt = float(d["width_pt"]), float(d["height_pt"])
        except (KeyError, IndexError, TypeError, ValueError):
            return None
    if not (w_pt > 0 and h_pt > 0):
        return None
    lx, ly = gx - ox, gy - oy
    if not (0 <= lx < w_pt and 0 <= ly < h_pt):
        return None
    return int(lx * frame.width / w_pt), int(ly * frame.height / h_pt)
