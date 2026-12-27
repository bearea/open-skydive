"""Text-only Qwen planner for bounded, local app commands."""
import os
import re
import unicodedata
from contextvars import ContextVar
from functools import lru_cache

from .. import instant
from . import spoken
from .bge import MODEL as BGE_MODEL
from .spoken_decoder import VerbDecoder

# Scoped to a single worker call, including nested site lookups.
progress = ContextVar("local_progress", default=lambda stage: None)


def with_progress(report, fn, *args):
    token = progress.set(report)
    try:
        return fn(*args)
    finally:
        progress.reset(token)


MODEL = BGE_MODEL.parent / "Qwen3-0.6B-4bit"

ACTIONS = dict(开="open", 切="activate", 藏="hide", 显="restore", 缩="minimize", 关="close", 退="quit")
SLOTS = spoken.SLOTS
PROMPT = """你是Mac操作规划器。甲乙丙丁是应用代号。按要求的先后顺序输出操作和代号，每个应用出现一次，不要解释。
开=打开启动，切=切换前台，藏=隐藏收起后台，显=恢复还原，缩=最小化，关=关闭窗口，退=退出程序。提问、叙述、否定、不支持或无法判断输出无。
例子：
启动甲 → 开甲
把甲收起来 → 藏甲
退出甲再打开乙 → 退甲开乙
切到甲然后最小化乙 → 切甲缩乙
恢复甲，关闭乙，再隐藏丙 → 显甲关乙藏丙
甲卡住了 → 无"""


class Planner:
    def __init__(self):
        if not (MODEL / "model.safetensors").is_file():
            raise FileNotFoundError(MODEL)
        import mlx.core as mx
        from mlx_lm import load
        from mlx_lm.models.cache import make_prompt_cache

        self.mx = mx
        self.model, self.tokenizer = load(str(MODEL), tokenizer_config={"local_files_only": True})
        self.system = {"role": "system", "content": PROMPT}
        self.prefix = self.tokens([self.system], False)
        self.cache = make_prompt_cache(self.model)
        mx.eval(self.model.model(mx.array([self.prefix]), cache=self.cache))
        self.decoders = {}
        self.ids = {}
        for char in ''.join(ACTIONS) + '无' + SLOTS:
            token, = self.tokenizer.encode(char, add_special_tokens=False)
            self.ids[char] = token

    def tokens(self, messages, generate):
        return self.tokenizer.apply_chat_template(messages, tokenize=True,
                                                  add_generation_prompt=generate, enable_thinking=False)

    def _verbs(self, sequence=False):
        key = "sequence" if sequence else "single"
        if key not in self.decoders:
            self.decoders[key] = VerbDecoder(self, sequence)
        return self.decoders[key]

    @staticmethod
    def _normalize(text):
        text = re.sub(r"^(?:请|帮我|先)+", "", text)
        text = re.sub(r"^(?:请)?运行(?=甲)", "启动", text)
        text = re.sub(r"^回到(?=甲)", "切到", text)
        text = re.sub(r"从最小化状态出来|从程序坞里拉回来", "恢复", text)
        text = re.sub(r"取消隐藏|还原", "恢复", text)
        if (view := instant.VIEW_APP.fullmatch(text)) and view[1] == "甲":
            return "切到甲"
        return "打开甲" if text == "开甲" else text

    def plan(self, masked, clauses):
        if os.environ.get("OPENSKYDIVE_QWEN_PLANNING") == "joint":
            return self.generate(masked, len(clauses))
        if not spoken.REF.search(masked):
            return self.generate(masked, 1)
        groups = spoken.phrases(masked, clauses)
        if groups is None and len(clauses) > 1:
            # The original short codes are most reliable for explicit steps.
            parts = []
            for slot, clause in zip(SLOTS, clauses):
                result = self.generate(self._normalize(clause.replace(slot, "甲")), 1)
                if not result:
                    return ""
                parts.append(result[0] + slot)
            return "".join(parts)

        progress.get()("Qwen3-0.6B · 规划操作")
        slots = "".join(s for s in SLOTS if s in masked)
        if groups is None and not spoken.REVISION.search(masked):
            return self._verbs().predict(self._normalize(masked), slots, multi=bool(re.search(r"再(?!次)", masked)))
        if not groups:
            decoder = self._verbs(sequence=True)
            if len(clauses) > 1:
                parts = []
                for slot, clause in zip(SLOTS, clauses):
                    result = decoder.predict(self._normalize(clause.replace(slot, "甲")))
                    if not result:
                        return ""
                    parts.append(result[0] + slot)
                return "".join(parts)
            return decoder.predict(self._normalize(masked), slots, multi=len(slots) > 1)
        if sum(len(g.slots) for g in groups) > len(SLOTS):
            return ""
        parts = []
        for phrase, objects in groups:
            result = self._verbs().predict(self._normalize(phrase))
            if not result:
                return ""
            parts.extend(result[0] + slot for slot in objects)
        return "".join(parts)

    def generate(self, masked, count):
        progress.get()("Qwen3-0.6B · 规划操作")
        ids = self.tokens([self.system, {"role": "user", "content": masked}], True)
        n = len(self.prefix)
        if ids[:n] != self.prefix or len(ids) + 2 * count > 2048:
            return ""
        mx = self.mx
        suffix = ids[n:]
        remaining = SLOTS[:count]
        plan = ""
        try:
            while remaining:
                for options in (''.join(ACTIONS) + '无', remaining):
                    choices = [self.ids[c] for c in options]
                    if len(options) > 1:
                        hidden = self.model.model(mx.array([suffix]), cache=self.cache)
                        logits = self.model.model.embed_tokens.as_linear(hidden[:, -1:, :])
                        idx = mx.argmax(logits[0, 0, mx.array(choices)]).item()
                        suffix = []
                    else:
                        idx = 0
                    char = options[idx]
                    if char == '无':
                        return ""
                    suffix.append(choices[idx])
                    plan += char
                remaining = remaining.replace(char, '')
            return plan
        finally:
            for layer in self.cache:
                layer.trim(layer.offset - n)


@lru_cache(maxsize=1)
def planner():
    # Both MLX libraries lazily import transformers. Concurrent first imports
    # can expose a partially initialized AutoTokenizer to the speech worker.
    # Only serialize cold initialization, never ordinary plan generation.
    from ..audio.local_speech import _lock as speech_lock

    with speech_lock:
        return Planner()


@lru_cache(maxsize=64)
def expand_site_name(short):
    """Ask the existing offline model for a brand, not a destination."""
    from mlx_lm import generate
    from mlx_lm.sample_utils import make_sampler

    progress.get()("Qwen3-0.6B · 识别网站简称")
    model = planner()
    prompt = model.tokens([{"role": "system", "content": "你是中文网站助手。回答网站中文全称。"},
                           {"role": "user", "content": short + "的全称是什么？"}], True)
    answer = generate(model.model, model.tokenizer, prompt=prompt, max_tokens=24, sampler=make_sampler(temp=0))
    m = re.search(r"全称是[ *：:]*([一-鿿]{2,16})", answer)
    return m[1] if m else None


class WebsiteNotFound(Exception):
    pass


SEPARATOR = r"[,;]?(?:接着|顺便|之后|然后|再(?!次)|并且|并|最后|同时)[,;]?|[,;]"


def _bind(text, names):
    from .intent_router import pattern

    if not names or len(text) > 100 or len(text.splitlines()) != 1:
        return None
    s = ''.join(unicodedata.normalize("NFKC", text).lower().split()).strip("。.! ")
    s = re.sub(r"^(?:能不能|可不可以|可以|能)(?:帮我)?(.+?)吗?[?]?$", r"\1", s)
    matches = list(pattern(tuple(names)).finditer(s))
    if not 1 <= len(matches) <= len(SLOTS):
        return None
    targets = []
    pieces = []
    start = 0
    for m in matches:
        pieces.append(s[start:m.start()])
        targets.append(names[m[0]])
        start = m.end()
    pieces.append(s[start:])
    rest = ''.join(pieces)
    if re.search(r"[甲乙丙丁<>]|[a-z0-9]|[。！!]|聊天|定位|转账|支付|文档|截图|输入|访问|点击", rest.replace("dock", "")):
        return None
    masked = ''.join(part + SLOTS[i] for i, part in enumerate(pieces[:-1])) + pieces[-1]
    return masked, targets


def prepare(text, names):
    from .intent_router import UNSUPPORTED

    bound = _bind(text, names)
    if not bound:
        return None
    masked, targets = bound
    # One explicitly named app per operation. Never truncate a compound request.
    clauses = re.split(SEPARATOR, masked)
    if len(clauses) != len(targets):
        return None
    for i, clause in enumerate(clauses):
        if clause == SLOTS[i]:
            return None
        if SLOTS[i] not in clause or UNSUPPORTED.search(clause):
            return None
    return masked, targets, clauses


def consistent(action, clause):
    # Closing a window and quitting a process require explicit, distinct intent.
    if ("退出" in clause) != (action == "quit"):
        return False
    close = re.search(r"关掉|关上|关闭|关一下|关下|关了|关窗口|^关[甲乙丙丁]", clause)
    if bool(close) != (action == "close"):
        return False
    # Reject a contradiction with an exact application command, but do not
    # require colloquial requests to match a second vocabulary of action cues.
    from .intent_router import view_target

    names = {slot: "target" for slot in SLOTS}
    direct = instant.app_action(clause, names)
    if direct:
        return direct.text.partition(" ")[0] == action
    if view_target(clause, names) or instant.installed_app(clause, names):
        return action == "open"
    return True


def app_steps(prepared, *, prediction=None):
    masked, targets, clauses = prepared
    if prediction is None:
        prediction = planner().plan(masked, clauses)
    if len(prediction) != 2 * len(targets) or prediction[1::2] != SLOTS[:len(targets)]:
        return None
    steps = []
    for symbol, target, clause in zip(prediction[::2], targets, clauses):
        action = ACTIONS.get(symbol)
        if not action or not consistent(action, clause):
            return None
        steps.append(instant.Intent("open", text=target) if action == "open"
                     else instant.Intent("app", text=f"{action} {target}"))
    return steps


def spoken_steps(text, names, inputs, prediction):
    """Ground a shared verb, correction or repeated reference against the original catalog."""
    from .intent_router import UNSUPPORTED, browser_request

    masked, targets, clauses = inputs
    if not prediction or not targets or _bind(text, names) != (masked, targets):
        return None
    # A website is a separate target, never a reference back to the browser.
    if browser_request(text) or any(browser_request(part) for part in re.split(SEPARATOR, text)):
        # A coordinated list of known apps (e.g. 浏览器和微信) has no URL argument.
        if not spoken.LIST.search(masked) or re.search(r"打开(?![甲乙丙丁])|访问|进入|官网|网页", masked):
            return None
    groups = spoken.phrases(masked, clauses)
    if groups is None and len(targets) == 1 and re.search(r"再(?!次)", masked):
        groups = spoken.phrases(masked.replace("再", "然后"), clauses)
    if not groups:
        return None
    # Check the original words too. Shortening “别打开” to a verb must not
    # turn a negation, a website or a request about an account into an action.
    check = re.sub(SEPARATOR, "", masked)
    check = re.sub(r"不对|哦不|啊不", "", check)
    if UNSUPPORTED.search(check) or re.search("播放|放歌|放音乐|音量|声音|计算|网址|页面|标签页", check):
        return None
    refs = [(slot, g.text) for g in groups for slot in g.slots]
    if len(refs) > len(SLOTS) or len(prediction) != 2 * len(refs):
        return None
    steps = []
    for (slot, phrase), symbol, actual in zip(refs, prediction[::2], prediction[1::2]):
        action = ACTIONS.get(symbol)
        if actual != slot or not action or slot not in SLOTS[:len(targets)]:
            return None
        if action != "quit" and not consistent(action, phrase):
            return None
        target = targets[SLOTS.index(slot)]
        steps.append(instant.Intent("open", text=target) if action == "open"
                     else instant.Intent("app", text=f"{action} {target}"))
    return steps


def close_tab(text):
    from .intent_router import BROWSER, PAGE_SUFFIX
    from .navigation import _PROFILE
    from .site_index import index, normalize, page_for

    s = "".join(text.split()).rstrip("。！!")
    s = re.sub(r"^(?:请)?(?:帮我)?", "", s)
    s = re.sub(rf"^{BROWSER}(?=把|关)", "浏览器", s, flags=re.I)
    if s.startswith(("浏览器关", "浏览器把")):
        s = re.sub(r"^浏览器(把|关掉|关闭|关上|关)", r"\1浏览器的", s)
    s = s.removeprefix("把")
    verb = r"(?:关掉|关闭|关上|关)"
    match = re.fullmatch(verb + r"(?:到)?(.+)", s) or re.fullmatch(r"(.+?)" + verb, s)
    if not match:
        return None
    target = match[1]
    title = re.sub(rf"^{BROWSER}的?", "", target, flags=re.I)
    title = re.sub(PAGE_SUFFIX, "", title)
    if title == target or not title:
        return None
    title = re.sub(r"^(?:刚刚|刚才)(?:打开)?的?", "", title)
    if re.fullmatch(r"[a-zA-Z]站", title):
        title = expand_site_name(title.upper())
    if not title or len(title) < 2 or "/" in title:
        raise WebsiteNotFound
    progress.get()("Brain · 查找标签页")
    page = page_for(title, index(_PROFILE).read())
    if page and normalize(title) not in normalize(page.title):
        # Chrome exposes titles in its tab strip. Never substitute the browser
        # itself when an alias resolves to a page with no usable title.
        title = page.title.strip()
        if len(title) < 2 or any(c in title for c in '/"\\\n\r'):
            raise WebsiteNotFound
    return instant.Intent("app", text="close_tab " + title)


def indexed_page(text):
    from .site_index import index, page_for
    from .navigation import _PROFILE
    text = re.sub(r"^(?:请|帮我)(?=打开|访问)", "", text.strip().rstrip("。！!"))
    match = re.fullmatch(r"(?:打开|访问)?(.{2,60})", text)
    if match and (text.startswith(("打开", "访问")) or "的" in text) and not re.search(r"不要|别|关闭|退出|关掉|删除|[？?]", text):
        page = page_for(match[1], index(_PROFILE).read())
        if page and (text.startswith(("打开", "访问")) or len(match[1]) >= 4 and (match[1] == page.title or "的" in match[1] and page.host.startswith(match[1].split("的")[0].lower() + "."))):
            return instant.Intent("website", text=page.url)
    return None


def split_media_launch(text, names):
    """Dictation sometimes joins a complete playback request to the next launch."""
    for match in re.finditer(r"(?:浏览器)?打开", text):
        first = text[:match.start()].rstrip(" 。")
        if first and playback(first, names):
            return first + "，" + text[match.start():]
    return text


def playback(text, names):
    command = instant.app_action(text, names)
    if command and command.text.partition(" ")[0] in {"play", "pause", "next_track", "previous_track", "volume"}:
        return command
    return None


def resolve(text, names, calculator=False, previous=None, *, proposals=None):
    """Return a complete, ordered list of typed tools or nothing. Runs on the MLX worker."""
    from .intent_router import browser_request, preview, repeated_site, website

    if not names or len(text) > 160 or len(text.splitlines()) != 1:
        return None
    # Dictation may put a comma between a site alias and its full name.
    # Resolve the pair before splitting actual multi-step instructions.
    if name := repeated_site(text):
        destination = website("浏览器打开" + name)
        if not destination:
            raise WebsiteNotFound
        return "本地网站", [destination]
    if browser_request(text):
        text = re.sub(r"(?i)(浏览器|chrome)\s*[，,]\s*(?=打开|访问|进入|前往|看|查看)", r"\1", text, count=1)
    # “然后再” is a single transition, while “声音再小一点” is one action.
    parts = re.split(r"[，,;；]?(?:(?:接着|顺便|之后|然后|并且|并|最后|同时)再?|(?<!声音)(?<!音量)再(?!次))[，,;；]?|[，,;；]", text)
    if len(parts) > len(SLOTS) or any(not part.strip() for part in parts):
        return None
    tabs = [None if instant.app_action(part, names) else close_tab(part) for part in parts]
    if len(parts) == 1 and tabs[0]:
        return "Chrome 标签页", [tabs[0]]
    if previous in names.values():
        names = {**names, "刚才那个": previous, "刚才的应用": previous, "它": previous}
    elif re.search(r"刚才那个|刚才的应用|它", parts[0]):
        return None
    # Resolve a requested URL before masking application names. An unresolved
    # destination must never degrade into a successful browser-only launch.
    if len(parts) == 1 and browser_request(text):
        destination = website(text)
        if not destination:
            raise WebsiteNotFound
        return "本地网站", [destination]
    mixed_web = any(tabs) or any(browser_request(part) for part in parts)
    if "它" in text and len(parts) > 1:
        names = {k: v for k, v in names.items() if k != "它"}
    parts = [re.sub(r"^(?:请|帮我)?先", "", part.strip()) for part in parts] if len(parts) > 1 else parts
    media = [playback(part, names) for part in parts] if len(parts) > 1 else [None]
    prepared = None if mixed_web or any(media) else prepare(text, names)
    if prepared and len(prepared[1]) == len(parts):
        if proposals and prepared == proposals[0]:
            _, prediction, guesses = proposals
            steps = app_steps(prepared, prediction=prediction or "")
            if steps:
                return "Qwen3-0.6B Planner", steps
            if guesses and len(parts) == 1:
                guess = guesses[0]
                candidate = preview(text, names, ranked=guess)
                if candidate and candidate.kind != "website" and consistent(guess.action, prepared[0]):
                    return "BGE", [candidate]
            if prediction is None:
                raise RuntimeError("local planner unavailable")
            return None
        # Exact commands have already returned from Session.start. Give the
        # local planner first choice on grounded, conversational phrasing.
        unavailable = None
        try:
            steps = app_steps(prepared)
        except (ImportError, OSError, RuntimeError) as exc:
            unavailable = exc
            steps = None
        if steps:
            return "Qwen3-0.6B Planner", steps
        if len(parts) == 1:
            fast = preview(text, names)
            if fast and fast.kind != "website":
                action = "open" if fast.kind == "open" else fast.text.partition(" ")[0]
                if consistent(action, prepared[0]):
                    return "BGE", [fast]
        if unavailable:
            raise unavailable
        return None
    if len(parts) == 1:
        fast = preview(text, names)
        if fast and fast.kind == "website":
            return "本地网站", [fast]
        page = indexed_page(text)
        return ("本地网站", [page]) if page else None
    # Mixed plans use existing parsers for arguments. No free-form model output
    # can become a URL, arithmetic expression, app identifier or key sequence.
    steps = []
    modeled = False
    for part, tab, player in zip(parts, tabs, media):
        intent = player or tab or (instant.calculator(part) if calculator else None)
        if not intent and browser_request(part):
            intent = website(part)
            if not intent:
                raise WebsiteNotFound
        if not intent and re.search("浏览器|chrome|网站|官网|访问|管理后台", part, re.I):
            if not instant.installed_app(part, names):
                intent = website(part)
        if not intent:
            if steps and steps[-1].kind in ("open", "app"):
                prior = steps[-1]
                target = prior.text if prior.kind == "open" else prior.text.partition(" ")[2]
                if target in names.values():
                    names = {**names, "它": target}
            if target := instant.installed_app(part, names):
                intent = instant.Intent("open", text=target)
            else:
                intent = instant.app_action(part, names)
        if not intent:
            candidate = prepare(part, names)
            if candidate and len(candidate[1]) == 1:
                result = app_steps(candidate)
                if not result:
                    return None
                intent = result[0]
                modeled = True
            elif part.startswith(("打开", "访问", "请打开", "帮我打开")):
                intent = indexed_page(part)
                if not intent:
                    raise WebsiteNotFound
        if not intent:
            return None
        steps.append(intent)
    return ("Qwen3-0.6B Planner" if modeled else "本地工具", steps)
