"""Local semantic fallback. Scores are cosine similarities, not probabilities."""
import re
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from functools import lru_cache

from ..instant import Intent
from .bge import Encoder

# Phrases describe actions, independent of the applications installed on the Mac.
EXAMPLES = {
    "open": "打开应用|启动应用|运行应用|把应用开起来|运行一下应用|帮我开一下应用|我想打开应用|把应用启动起来",
    "activate": "切换到应用|转到应用|调出应用|把应用放到最前面|回到应用|切回应用|把应用叫到前面|把应用切回来|把应用切到前台|把应用调出来",
    "hide": "隐藏应用|收起应用|把应用藏起来|把应用收起来|应用先放一边|把应用放到后台|先把应用藏一会儿|让应用暂时消失|把应用先藏一下",
    "restore": "恢复应用|还原应用窗口|取消隐藏应用|把应用重新显示出来|把应用从程序坞恢复|把应用窗口还原|从最小化状态还原应用|把隐藏起来的应用显示回来|让应用恢复原来的大小",
    "minimize": "最小化应用|把应用缩到程序坞|应用缩到最小|把应用放到dock里|把应用窗口最小化|把应用缩到任务栏",
    "close": "关闭应用|把应用关上|把应用关掉|关闭应用窗口|关掉应用当前窗口|应用窗口关一下",
    "quit": "退出应用|彻底退出应用|把应用退出去|请退出应用|退出应用程序",
    "other": "应用是什么|应用怎么用|应用出了问题|应用卡住了|看看应用|查看应用消息|应用在运行吗|应用设置|应用闪退|应用正在后台运行|应用已关闭|应用自动退出|应用保持开着|应用就这样放着|我之前打开了应用|解释什么是关闭应用|我没让你退出应用|应用无法打开|打开应用文件|应用",
}


# BGE cannot reliably distinguish the scope of negation, secondary actions,
# account actions or reported speech. Do not infer an OS action on those.
UNSUPPORTED = re.compile(
    r"[勿没不别且和或,;?]|禁止|无需|千万|取消(?!隐藏)|撤销|除了|只要|如果|假如|万一|强制"
    r"|什么|么$|准备|计划|考虑|假设|请问|说过|说说|只是|怎么|怎样|如何|是否|为什么|能否|吗|呢|何时|多久|什么时候|想知道|好像|应该"
    r"|留着|保留|刚|过了|[关退]了|(?:退出|最小化|隐藏|启动|打开)了|昨天|上次|前天|之前|曾经|定时|分钟|秒后|明天|稍后|提醒|接着|顺便|之后|然后|再(?!次)"
    r"|图标|登录|登陆|[帐账][号户]|注销|被|已经|自动|闪退|通知|设置|播放|暂停|停止|结束|卸载|保持|就好"
    r"|为啥|老是|自己|担心|害怕|我怕|更新|(?:真|太|好|很)(?:慢|小|大|卡)|群聊"
    r"|发送|删除|文件|消息|搜索|密码|所有|全部|网页|官网|网站|管理后台|帮我看|帮我写"
)


@lru_cache(maxsize=8)
def pattern(keys):
    return re.compile("|".join(re.escape(k) for k in sorted(keys, key=len, reverse=True) if k))


def extract(text, names):
    if not names or not 1 <= len(text) <= 100 or len(text.splitlines()) != 1:
        return None
    s = "".join(unicodedata.normalize("NFKC", text).lower().split()).strip("。.! ")
    matches = list(pattern(tuple(names)).finditer(s))
    if len(matches) != 1:
        return None
    m = matches[0]
    masked = s[:m.start()] + "应用" + s[m.end():]
    masked = re.sub(r"^(?:能不能|可不可以|可以|能)(?:帮我)?(.+?)吗?[?]?$", r"\1", masked)
    if UNSUPPORTED.search(masked):
        return None
    if re.search(r"[a-z0-9]", masked.replace("dock", "")):
        return None
    if re.search(r"应用.*(?:打开|访问|进入|前往)(?!一下|吧|了|$).+", masked):
        return None
    masked = re.sub(r"^(?:麻烦|请)?(?:帮忙|帮我|给我)?", "", masked).rstrip("吧呗")
    return masked, names[m[0]]


@dataclass(frozen=True)
class Prediction:
    action: str
    target: str
    score: float
    margin: float

    @property
    def confident(self):
        return self.score >= 0.80 and self.margin >= 0.025

    def intent(self, text):
        if self.action == "other" or not self.confident:
            return None
        return self.guarded(text)

    def guarded(self, text):
        if self.action == "quit" and (text.count("退出") != 1 or re.search(r"关|藏|最小化|切换|打开", text)):
            return None
        if self.action == "close" and not re.search("关掉|关上|关闭|关了|关一下", text):
            return None
        if self.action == "open":
            return Intent("open", text=self.target)
        return Intent("app", text=f"{self.action} {self.target}")


class Router:
    def __init__(self):
        self.encoder = Encoder()
        self.labels = []
        examples = []
        for label, phrases in EXAMPLES.items():
            for phrase in phrases.split("|"):
                self.labels.append(label)
                vector = self.encoder.encode(phrase)
                self.encoder.mx.eval(vector)
                examples.append(vector)
        self.bank = self.encoder.mx.stack(examples)
        self.encoder.mx.eval(self.bank)

    def rank(self, masked, target):
        scores = (self.bank @ self.encoder.encode(masked)).tolist()
        top = {}
        for label, score in zip(self.labels, scores):
            top[label] = max(score, top.get(label, -1))
        first, second = sorted(top, key=top.get, reverse=True)[:2]
        return Prediction(first, target, top[first], top[first] - top[second])


@lru_cache(maxsize=1)
def router():
    return Router()

# All calls share one model and one worker, separate from the speech decoder.
worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="bge")


def website(text):
    """Ground navigation in local, filtered destinations; never emit generated URLs."""
    from .navigation import candidates, safe

    query = re.fullmatch(
        r"(?:请|帮我)?(?:(?:用|使用|打开)?(?:谷歌浏览器|浏览器|chrome)[，,]?)?"
        r"(?:打开|访问|进入|前往)(?:一下)?(.{2,60})", text.strip().rstrip("。！!"), re.I,
    )
    if not query or UNSUPPORTED.search(re.sub("管理后台|官网|网站", "", query[1])):
        return None
    options = [(name, url) for name, url in candidates(query[1]) if safe(url)]
    if len(options) == 1:
        return Intent("website", text=options[0][1])
    if len(options) < 2:
        return None
    encode = router().encoder.encode
    vector = encode(query[1])
    scores = sorted(((vector @ encode(name + " " + url.split("/")[2])).item(), url)
                    for name, url in options)
    if scores[-1][0] >= 0.78 and scores[-1][0] - scores[-2][0] >= 0.05:
        return Intent("website", text=scores[-1][1])
    return None


def warmup():
    from .local_planner import MODEL, planner

    if (MODEL / "model.safetensors").is_file():
        router()
        planner()


def preview(text, names):
    if len(text) > 100 or len(text.splitlines()) != 1:
        return None
    pair = extract(text, names)
    if pair is not None:
        guess = router().rank(*pair)
        if "还原" in pair[0] and guess.action != "restore":
            return None
        if guess.confident:
            return guess.intent(text)
        return None
    if re.search(r"浏览器|官网|网站|管理后台|chrome|访问|https?://", text, re.I):
        return website(text)
    return None


def background(text, names):
    """Only act on one grounded, reversible operation. No free-form commands."""
    from .local_planner import ACTIONS, planner, prepare

    intent = preview(text, names)
    if intent and intent.kind == "website":
        return intent
    prepared = prepare(text, names)
    if not prepared:
        return None
    masked, targets, clauses = prepared
    if len(targets) != 1 or re.search("退出|关闭|关掉|关上|关一下|关了|看看|查看|读取|读一下|查一下", masked):
        return None
    if intent:
        action = "open" if intent.kind == "open" else intent.text.split(" ", 1)[0]
    else:
        plan = planner().plan(masked, clauses)
        if len(plan) != 2 or plan[1] != "甲":
            return None
        action = ACTIONS.get(plan[0])
    # A model prediction alone cannot authorize an operation. Require an
    # explicit action cue, and reject conflicting cues rather than guessing.
    cues = {
        "open": "打开|启动|运行|开个|开一下|开起来",
        "activate": "切到|切换|转到|切回|前台|调出|最前|回到|焦点",
        "hide": "收起|隐藏|藏起|藏一下|后台|放一边",
        "restore": "恢复|还原|重新显示|取消隐藏",
        "minimize": "最小化|程序坞|dock|缩到最小",
    }
    evidence = masked.replace("取消隐藏", "恢复")
    matches = [label for label, cue in cues.items() if re.search(cue, evidence)]
    if matches != [action]:
        return None
    target = targets[0]
    if action == "open":
        return Intent("open", text=target)
    return Intent("app", text=f"{action} {target}")


def view_target(text, names):
    """Resolve a viewing request to an app only, never a claim about its contents."""
    s = "".join(unicodedata.normalize("NFKC", text).lower().split()).strip("。.!?")
    prefix = re.match(
        r"(?:请)?(?:帮我|给我|我想|让我)?(?:去)?(?:看一看|看看|查看|看下|看|查一下|检查|打开|调出|进入|读一下)"
        r"(?:一下)?(?:我的)?", s
    )
    if prefix:
        s = s[prefix.end():]
    elif "有没有" not in s:
        return None
    s = re.sub(r"(?:吧|吗|呢)$", "", s)
    for subject in (s, re.sub(r"^(?:今天|最近|最新|未读)的?", "", s)):
        if subject in names:
            return names[subject]
        for alias in sorted(names, key=len, reverse=True):
            if alias and subject.startswith(alias) and re.fullmatch(
                r"(?:里面|里|上)?的?(?:有没有)?(?:最新|未读|新|最近|今天)?的?"
                r"(?:消息|短信|信息|聊天记录|通知|收件箱|邮件|日程|提醒|未读消息)", subject[len(alias):]
            ):
                return names[alias]
    return None
