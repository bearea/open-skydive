"""Short, per-utterance vocabulary hints for local Qwen3-ASR only."""
import re
from itertools import zip_longest

from ..instant import _ACTIONS


def _key(word):
    return word.lower().replace(" ", "").removesuffix(".app")


def vocabulary(names, priority=(), partial=""):
    # Take one representative verb per Brain action instead of every synonym.
    verbs = {}
    for word, action in _ACTIONS.items():
        verbs.setdefault(action, word)
    common = ("打开", "启动", *verbs.values(), "收起", "切换到", "浏览器", "管理后台",
              "计算器", "算一下", "乘以", "除以", "停止", "不要", "scroll", "click", "press", "zoom", "tab", "type")
    terms = {_key(word): word for word in common}
    # Keep the spoken abbreviation even when the Latin vocabulary is crowded.
    if names.get("teams") == "360Teams":
        terms.update({"teams": "Teams", "360teams": "360Teams"})
    priority = {_key(w) for w in priority if isinstance(w, str)}
    partial = _key(partial)
    localized = {target for alias, target in names.items() if not alias.isascii()}
    highlighted, chinese, latin = [], [], []
    for alias, target in names.items():
        if alias.endswith(".app"):
            continue
        canonical = target.removesuffix(".app")
        name = canonical if _key(canonical) == alias else alias
        if not re.fullmatch(r"[\w .·+&-]{2,32}", name):
            continue
        # Do not turn a fragment such as "Air" into a specific installed
        # application. A wrong partial caption must not amplify its own error.
        overlap = (bool(re.search(r"(?<![a-z0-9])" + re.escape(alias) + r"(?![a-z0-9])", partial))
                   if alias.isascii() else any(pair in partial for pair in re.findall(r"[一-鿿]{2}", alias)))
        if overlap or _key(target) in priority or alias in priority:
            highlighted.append((not overlap, name))
        elif not name.isascii():
            # A mixed-case product name often has a short Chinese alias.
            product = any(c.isupper() for c in canonical[1:]) and " " not in canonical
            chinese.append((not product, not any(c.isascii() for c in name), len(name), name))
        else:
            latin.append((not any(c.isdigit() for c in name), target in localized, " " in name, len(name), name))

    # Alternate languages so that neither set crowds out the other.
    ordered = [name for _, name in sorted(highlighted)]
    for pair in zip_longest(sorted(chinese), sorted(latin)):
        ordered.extend(item[-1] for item in pair if item)
    for word in ordered:
        terms.setdefault(_key(word), word)
        if len(terms) == 72:
            break
    return tuple(terms.values())


def unresolved_window_action(text, names):
    """Only retry a short window command with a missing application target."""
    from ..instant import app_action

    if not names or app_action(text, names):
        return None
    compact = "".join(text.split()).rstrip("。.!！")
    m = re.fullmatch(r"(?:请)?(?:帮我)?(最小化|关闭|关掉|收起|隐藏|恢复)([一-鿿A-Za-z0-9]{2,12})", compact)
    if not m or re.search(r"网页|网站|浏览器|chrome|标签|页面|然后|并且|不要|取消|电脑|系统|站$", m[2], re.I):
        return None
    return _ACTIONS.get(m[1])
