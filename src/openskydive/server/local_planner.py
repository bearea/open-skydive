"""Text-only Qwen planner for bounded, local app previews."""
import asyncio
import os
import re
import unicodedata
from functools import lru_cache

from ..commands import quote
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
            text = re.sub(r"^(?:请|帮我)?先", "", clause.replace(slot, "甲"))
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
    if re.search(r"[甲乙丙丁<>]|[a-z0-9]|文档|截图|输入|写|天气|访问|点击|运行中|仍然|还在|重装|一会儿", rest.replace("dock", "")):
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


class LocalProvider:
    """Native Brain stream adapter. Only the anonymized request reaches MLX."""
    name = "local-qwen3-planner"

    def __init__(self, prepared, sink):
        self.prepared = prepared
        self.sink = sink
        self.lines = []

    async def stream(self, messages, *, images, max_tokens):
        from .intent_router import worker

        masked, targets, clauses = self.prepared
        count = len(targets)
        if self.sink.s.mode != "dry-run" or max_tokens < 2 * count:
            return
        plan = await asyncio.get_running_loop().run_in_executor(
            worker, lambda: planner().plan(masked, clauses))
        if not plan or len(plan) != count * 2 or plan[1::2] != SLOTS[:count]:
            return
        lines = []
        for action, target, clause in zip(plan[::2], targets, clauses):
            if action not in ACTIONS or ('退出' in clause) != (action == '退'):
                return
            if (action == '关') != bool(re.search(r"关掉|关上|关闭|关了|关一下", clause)):
                return
            if action == "藏" and re.search("取消隐藏|程序坞|dock|焦点", clause):
                return
            if action == '退' and re.search("关|藏|最小化|切换|打开", clause):
                return
            lines.append("open " + quote(target) if action == "开"
                         else "app " + quote(ACTIONS[action] + " " + target))
        if self.sink.s.mode != "dry-run":
            return
        self.lines = lines
        self.sink.preview_queue = lines.copy()
        yield "\n".join(lines) + '\ndone "本地操作预览"\n'
