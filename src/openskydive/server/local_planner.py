"""Text-only Qwen planner for bounded, local app commands."""
import os
import re
import unicodedata
from functools import lru_cache

from .. import instant
from .bge import MODEL as BGE_MODEL

MODEL = BGE_MODEL.parent / "Qwen3-0.6B-4bit"

ACTIONS = dict(开="open", 切="activate", 藏="hide", 显="restore", 缩="minimize", 关="close", 退="quit")
SLOTS = "甲乙丙丁"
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
        self.ids = {}
        for char in ''.join(ACTIONS) + '无' + SLOTS:
            token, = self.tokenizer.encode(char, add_special_tokens=False)
            self.ids[char] = token

    def tokens(self, messages, generate):
        return self.tokenizer.apply_chat_template(messages, tokenize=True,
                                                  add_generation_prompt=generate, enable_thinking=False)

    def plan(self, masked, clauses):
        if os.environ.get("OPENSKYDIVE_QWEN_PLANNING") == "joint":
            return self.generate(masked, len(clauses))
        # Bind each explicitly ordered clause to its own target. Reuse the
        # fixed system prefix only, never the previous request's prediction.
        parts = []
        for slot, clause in zip(SLOTS, clauses):
            text = re.sub(r"^(?:请|帮我|先)+", "", clause.replace(slot, "甲"))
            # Normalize overlapping verbs (e.g. "取消隐藏" means restore).
            text = re.sub(r"^(?:请)?运行(?=甲)", "启动", text)
            text = re.sub(r"^回到(?=甲)", "切到", text)
            text = re.sub(r"从最小化状态出来|从程序坞里拉回来", "恢复", text)
            text = re.sub(r"取消隐藏|还原", "恢复", text)
            text = re.sub(r"^(?:开|看|看看|看一下)甲$", "打开甲", text)
            result = self.generate(text, 1)
            if not result:
                return ""
            parts.append(result[0] + slot)
        return "".join(parts)

    def generate(self, masked, count):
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


def prepare(text, names):
    from .intent_router import pattern, UNSUPPORTED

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
    if re.search(r"[甲乙丙丁<>]|[a-z0-9]|[。！!]|聊天|定位|发一|转账|支付|文档|截图|输入|写|天气|访问|点击|运行中|仍然|还在|重装|一会儿", rest.replace("dock", "")):
        return None
    masked = ''.join(part + SLOTS[i] for i, part in enumerate(pieces[:-1])) + pieces[-1]
    # One explicitly named app per operation. Never truncate a compound request.
    clauses = re.split(r"[,;]?(?:接着|顺便|之后|然后|再(?!次)|并且|并|最后|同时)[,;]?|[,;]", masked)
    if len(clauses) != len(targets):
        return None
    for i, clause in enumerate(clauses):
        if clause == SLOTS[i]:
            return None
        if SLOTS[i] not in clause or UNSUPPORTED.search(clause):
            return None
    return masked, targets, clauses


# A cue authorizes a class of actions, never an app name, URL or keystroke.
# Resolve overlapping cues before asking the model to disambiguate.
CUES = {
    "open": r"打开|启动|运行|想用|想使用|用一下|开个|开一下|开起来|开出来|开启|开下|拉起|(?:开|看看?|看一下)[甲乙丙丁]$",
    "activate": r"切|转到|前台|调出|最前|回到|焦点|叫到|带我去|置前|调到|激活|唤起|回去|返回|回[甲乙丙丁]去|前面|调回来",
    "hide": r"收起|隐藏|藏|后台|一边|一旁|收走|躲|暂时消失|收一下|收下|搁|消失|收了",
    "restore": r"恢复|还原|复原|重新展示|重新出现|显示|可见|拉回来|拉回|取消隐藏",
    "minimize": r"最小|程序坞|dock|缩到|缩至|任务栏|坞里",
    "close": r"关掉|关上|关闭|关一下|关下|关了",
    "quit": r"退出",
}


def allowed(clause):
    evidence = clause.replace("取消隐藏", "恢复").replace("退出运行", "退出")
    if re.search(r"从最小化状态出来|隐藏的.+回来|从程序坞.+回来", evidence):
        evidence = re.sub("最小化|隐藏|程序坞", "恢复", evidence)
    evidence = evidence.replace("正在运行的", "")
    evidence = re.sub(r"回到原来的大小", "恢复", evidence)
    if re.search("切|回去", evidence):
        evidence = evidence.replace("看", "")
    labels = {k for k, v in CUES.items() if re.search(v, evidence)}
    if "restore" in labels and re.search("从|被隐藏|隐藏起来的", clause):
        labels -= {"minimize", "hide"}
    return labels.pop() if len(labels) == 1 else None


def app_steps(prepared):
    masked, targets, clauses = prepared
    cues = [allowed(c) for c in clauses]
    if not all(cues):
        return None
    prediction = planner().plan(masked, clauses)
    if len(prediction) != 2 * len(targets) or prediction[1::2] != SLOTS[:len(targets)]:
        return None
    steps = []
    for symbol, target, cue, clause in zip(prediction[::2], targets, cues, clauses):
        action = ACTIONS.get(symbol)
        if not action or action != cue:
            # Never let a mismatched prediction close or quit an application.
            if len(targets) == 1 or action in (None, "close", "quit") or cue in ("close", "quit"):
                return None
            from .intent_router import router

            guess = router().rank(re.sub("[甲乙丙丁]", "应用", clause), target)
            if not guess.confident or guess.action != cue:
                return None
            action = guess.action
        steps.append(instant.Intent("open", text=target) if action == "open"
                     else instant.Intent("app", text=f"{action} {target}"))
    return steps


def resolve(text, names, calculator=False, previous=None):
    """Return a complete, ordered list of typed tools or nothing. Runs on the MLX worker."""
    from .intent_router import preview, website

    if not names or len(text) > 160 or len(text.splitlines()) != 1:
        return None
    parts = re.split(r"[，,;；]?(?:接着|顺便|之后|然后|再(?!次)|并且|并|最后|同时)[，,;；]?|[，,;；]", text)
    if len(parts) > len(SLOTS) or any(not part.strip() for part in parts):
        return None
    if previous in names.values():
        names = {**names, "刚才那个": previous, "刚才的应用": previous, "它": previous}
    elif re.search(r"刚才那个|刚才的应用|它", parts[0]):
        return None
    if len(parts) == 1 or re.match(r"^(?:打开)?(?:谷歌浏览器|浏览器|chrome)[，,]", text, re.I):
        fast = preview(text, names)
        if fast and fast.kind == "website":
            return "本地网站", [fast]
    else:
        fast = None
    if "它" in text and len(parts) > 1:
        names = {k: v for k, v in names.items() if k != "它"}
    prepared = prepare(text, names)
    if prepared and len(prepared[1]) == len(parts):
        if fast and len(prepared[1]) == 1:
            action = "open" if fast.kind == "open" else fast.text.partition(" ")[0]
            if action == allowed(prepared[0]):
                return "BGE", [fast]
        steps = app_steps(prepared)
        return ("Qwen3-0.6B Planner", steps) if steps else None
    if len(parts) == 1:
        return None
    # Mixed plans use existing parsers for arguments. No free-form model output
    # can become a URL, arithmetic expression, app identifier or key sequence.
    steps = []
    modeled = False
    for part in parts:
        part = re.sub(r"^(?:请|帮我)?先", "", part.strip())
        intent = instant.calculator(part) if calculator else None
        if not intent and re.search("浏览器|chrome|网站|官网|访问|管理后台", part, re.I):
            if not instant.installed_app(part, names):
                intent = website(part)
        if not intent:
            if steps and steps[-1].kind in ("open", "app"):
                prior = steps[-1]
                target = prior.text if prior.kind == "open" else prior.text.partition(" ")[2]
                names = {**names, "它": target}
            candidate = prepare(part, names)
            if candidate and len(candidate[1]) == 1:
                result = app_steps(candidate)
                if not result:
                    return None
                intent = result[0]
                modeled = True
            else:
                intent = instant.app_action(part, names)
        if not intent:
            return None
        steps.append(intent)
    return ("Qwen3-0.6B Planner" if modeled else "本地工具", steps)
