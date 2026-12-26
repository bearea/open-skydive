"""Offline, single-token intent classification for ambiguous app previews."""
from dataclasses import replace
from functools import lru_cache

from openskydive.server.bge import MODEL as BGE_MODEL

MODEL = BGE_MODEL.parent / "Qwen3-0.6B-4bit"
LABELS = dict(A="open", B="activate", C="hide", D="restore", E="minimize", F="close", G="quit")
PROMPT = """你是一个意图分类器，请根据输入选择对应的类别，仅输出标签。
打开应用=A
切换、前台=B
隐藏、收起、后台=C
恢复、还原=D
最小化=E
关闭=F
退出=G
非指令=X
示例：
打开微信 → A
切到微信 → B
隐藏微信 → C
恢复微信 → D
最小化微信 → E
关闭微信 → F
退出微信 → G
微信好慢 → X"""


class Classifier:
    def __init__(self):
        if not (MODEL / "model.safetensors").is_file():
            raise FileNotFoundError(MODEL)
        import mlx.core as mx
        from mlx_lm import load

        from mlx_lm.models.cache import make_prompt_cache

        self.mx = mx
        self.model, self.tokenizer = load(str(MODEL), tokenizer_config={"local_files_only": True})

        self.system = {"role": "system", "content": PROMPT}
        self.prefix = self.tokenizer.apply_chat_template(
            [self.system], tokenize=True, add_generation_prompt=False, enable_thinking=False,
        )
        self.cache = make_prompt_cache(self.model)
        mx.eval(self.model.model(mx.array([self.prefix]), cache=self.cache))

    def predict(self, masked):
        ids = self.tokenizer.apply_chat_template(
            [self.system, {"role": "user", "content": masked}],
            tokenize=True, add_generation_prompt=True, enable_thinking=False,
        )
        n = len(self.prefix)
        if len(ids) >= 2048 or ids[:n] != self.prefix:
            return None
        # A single forward pass. Never decode free text or run a reasoning loop.
        # The single intent worker owns this cache. Discard the full user suffix
        # after every call, including when inference fails.
        try:
            hidden = self.model.model(self.mx.array([ids[n:]]), cache=self.cache)
            logits = self.model.model.embed_tokens.as_linear(hidden[:, -1:, :])
            token = self.mx.argmax(logits).item()
        finally:
            for layer in self.cache:
                layer.trim(layer.offset - n)
        return LABELS.get(self.tokenizer.decode([token]).strip())


@lru_cache(maxsize=1)
def classifier():
    return Classifier()


def fallback(guess, masked, text):
    from legacy_intent import classifier

    if guess.action == "other" or guess.score < 0.80:
        return None
    if guess.action == "restore" and "最小化" in masked and not re.search("恢复|还原|从", masked):
        return None
    try:
        action = classifier().predict(masked)
    except (ImportError, OSError, ValueError, RuntimeError):
        return None
    if action != guess.action:
        return None
    intent = guess.guarded(text)
    return replace(intent, source="Qwen3-0.6B") if intent else None
