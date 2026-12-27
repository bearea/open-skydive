"""Concurrent recognition for local commands. Only the session may dispatch actions."""
import re
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache

from .. import instant
from . import intent_router as ir
from . import local_planner as lp
from .deletion import destructive, system_power

# resolve runs on the single Qwen worker, which owns the mutable prefix cache.
# Neither peer may call into the Qwen planner or touch session state.
_embeddings = ThreadPoolExecutor(max_workers=1, thread_name_prefix="local-bge")
_rules = ThreadPoolExecutor(max_workers=1, thread_name_prefix="local-brain")


def inputs(text, names):
    """Bind names without filtering questions, negatives or unknown targets."""
    s = "".join(unicodedata.normalize("NFKC", text).lower().split()).strip("。.! ")
    s = re.sub(r"^(?:能不能|可不可以|可以|能)(?:帮我)?(.+?)吗?[?]?$", r"\1", s)
    targets = []

    def replace(m):
        targets.append(names[m[0]])
        return lp.SLOTS[(len(targets) - 1) % len(lp.SLOTS)]

    masked = ir.pattern(tuple(names)).sub(replace, s) if names else s
    clauses = re.split(lp.SEPARATOR, masked)
    if not (1 <= len(targets) == len(clauses) <= len(lp.SLOTS)):
        clauses = [masked]
    return masked, targets, clauses


@lru_cache(maxsize=1)
def _stream():
    import mlx.core as mx
    return mx.new_stream(mx.default_device())


def rank(clauses, targets):
    import mlx.core as mx
    with mx.stream(_stream()):
        router = ir.router()
        return [router.rank(ir.normalize_request(clause.replace(lp.SLOTS[i], "应用")[:200]),
                            targets[i] if i < len(targets) else "")
                for i, clause in enumerate(clauses)]


def direct(text, names, calculator, platform, last_scroll, now, recent_volume=False):
    match = instant.app_action(text, names)
    if not match and recent_volume:
        if level := instant.output_level(text.strip().rstrip("。！!"), followup=True):
            match = instant.Intent("app", text=f"volume {level}")
    if not match and calculator:
        match = instant.calculator(text)
    if not match:
        match = instant.match(text, last_scroll=last_scroll, now=now, platform=platform, app_names=names)
    if not match and (target := ir.view_target(text, names)):
        match = instant.Intent("open", text=target)
    return match


def timed(fn, *args):
    start = time.perf_counter()
    try:
        result = fn(*args)
    except (ImportError, OSError, RuntimeError, ValueError) as exc:
        return None, type(exc).__name__
    return result, f"{(time.perf_counter() - start) * 1000:.1f} ms"


def predict(masked, clauses):
    return lp.planner().plan(masked, clauses)


def resolve(text, names, calculator=False, previous=None, *, platform="macos", last_scroll=None, now=0, recent_volume=False):
    text = lp.split_media_launch(instant.normalize_modifiers(text), names)
    masked, targets, clauses = inputs(text, names)
    bge = _embeddings.submit(timed, rank, clauses, targets)
    brain = _rules.submit(timed, direct, text, names, calculator, platform, last_scroll, now, recent_volume)
    prediction, qt = timed(predict, masked, clauses)
    guesses, bt = bge.result()
    exact, rt = brain.result()
    lp.progress.get()(f"Brain {rt} · BGE {bt} · Qwen3-0.6B {qt}")

    # Decisions start here. Never turn an unbound prediction into a command.
    if system_power(text) or destructive(text):
        reason = "已禁止关机或重启电脑" if system_power(text) else "已拦截删除操作"
        return "Brain", [instant.Intent("notice", text=reason)]
    if exact:
        return "Brain", [exact]
    steps = lp.spoken_steps(text, names, (masked, targets, clauses), prediction)
    if steps:
        return "Qwen3-0.6B Planner", steps
    return lp.resolve(text, names, calculator, previous,
                      proposals=((masked, targets, clauses), prediction, guesses))
