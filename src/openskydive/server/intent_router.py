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
    r"勿|没|不|别|禁止|无需|取消(?!隐藏)|撤销|如果|假如|强制|[或,;?]"
    r"|什么|怎么|怎样|如何|是否|为什么|吗|么$|呢|计划|准备|已经|自动|闪退|卡住了|定时|提醒"
    r"|登录|登陆|[帐账][号户]|注销|播放|暂停|停止|卸载|群聊"
    r"|发送|删除|文件|消息|搜索|密码|网页|官网|网站|管理后台|接着|顺便|之后|然后|再(?!次)"
)


@lru_cache(maxsize=8)
def pattern(keys):
    return re.compile("|".join(re.escape(k) for k in sorted(keys, key=len, reverse=True) if k))


def normalize_request(masked):
    return re.sub(r"^(?:麻烦|请)?(?:帮忙|帮我|给我)?", "", masked).rstrip("吧呗")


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
    masked = normalize_request(masked)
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
        from .local_planner import progress
        progress.get()("BGE · 识别操作意图")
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


BROWSER = r"(?:谷歌浏览器|浏览器|chrome(?:浏览器)?)(?:里面|里|中|上)?"
WEB_VERB = r"(?:打开|访问|进入|前往|看看|看一看|查看|看下|看)(?:一下)?"
PAGE_SUFFIX = r"的?(?:标签页|网页|页面|网站|官网|首页)$"


def repeated_site(text):
    """Collapse a spoken abbreviation and full name only when they agree."""
    from .local_planner import expand_site_name

    s = "".join(text.split()).rstrip("。！!.")
    match = re.fullmatch(
        rf"(?:请)?(?:帮我)?(?:(?:用|使用|打开)?{BROWSER}[，,]?)?{WEB_VERB}"
        r"([a-z]站)[，,。.]?([一-鿿]{2,16})", s, re.I)
    if match:
        full = re.sub(PAGE_SUFFIX, "", match[2])
        if full and expand_site_name(match[1].upper()) == full:
            return full
    return None


def browser_target(text):
    s = re.sub(r"^(?:请)?(?:帮我|给我|我想)?", "", "".join(text.split()).rstrip("。！!"))
    for prefix in (rf"(?:用|使用|打开)?{BROWSER}[，,]?{WEB_VERB}",
                   rf"{WEB_VERB}{BROWSER}的?", WEB_VERB):
        match = re.fullmatch(prefix + r"(.+)", s, re.I)
        if match:
            target = match[1]
            if re.fullmatch(BROWSER, target, re.I):
                return None
            if prefix == WEB_VERB and not re.search(PAGE_SUFFIX, target):
                return None
            return re.sub(PAGE_SUFFIX, "", target)
    return None


def browser_request(text):
    return browser_target(text) is not None


def website(text):
    """Ground navigation in local, filtered destinations; never emit generated URLs."""
    from .navigation import candidates, safe, title_homepage

    from .local_planner import progress
    progress.get()("Brain · 查询浏览器索引")
    query = browser_target(text)
    if query is None:
        match = re.fullmatch(r"(?:请|帮我)?" + WEB_VERB + r"(.{2,60})", text.strip().rstrip("。！!"))
        query = match[1] if match else ""
    if not 2 <= len(query) <= 60 or UNSUPPORTED.search(re.sub("管理后台|官网|网站", "", query)):
        return None
    from .navigation import _PROFILE, _DOMAIN
    from .site_index import index, page_for

    options = [(name, url) for name, url in candidates(query) if safe(url)]
    # Prefer a matching homepage over e.g. a messages subdomain. The
    # destination must already exist locally, never synthesize a domain.
    from urllib.parse import urlsplit

    name = re.sub(r"(?:的)?(?:网站|官网|首页)$", "", query).strip().casefold()
    if re.fullmatch(r"[a-z]站", name) and not options:
        from .local_planner import expand_site_name

        # An expansion can only look up a local title, never supply a URL.
        name = expand_site_name(name.upper())
        if not name:
            return None
        url = title_homepage(name)
        return Intent("website", text=url) if url else None
    if len(options) > 1 and re.search(r"[一-鿿]", name):
        home = title_homepage(name)
        if home and any(url == home for _, url in options):
            return Intent("website", text=home)
    if re.fullmatch(r"[a-z0-9-]+", name):
        homes = {url for _, url in options if urlsplit(url).path in ("", "/")
                 and urlsplit(url).hostname.removeprefix("www.").split(".")[0] == name}
        if len(homes) == 1:
            return Intent("website", text=homes.pop())
    if not _DOMAIN.search(query):
        page = page_for(query, index(_PROFILE).read())
        if page:
            return Intent("website", text=page.url)
    if len(options) == 1:
        return Intent("website", text=options[0][1])
    if len(options) < 2:
        return None
    progress.get()("BGE · 匹配网页")
    encode = router().encoder.encode
    vector = encode(query)
    scores = sorted(((vector @ encode(name + " " + url.split("/")[2])).item(), url)
                    for name, url in options)
    if scores[-1][0] >= 0.78 and scores[-1][0] - scores[-2][0] >= 0.05:
        return Intent("website", text=scores[-1][1])
    return None


def warmup():
    from .local_planner import MODEL, planner
    from .navigation import _PROFILE
    from .site_index import index

    index(_PROFILE).watch()

    if (MODEL / "model.safetensors").is_file():
        router()
        planner()


def preview(text, names, *, ranked=None):
    if len(text) > 100 or len(text.splitlines()) != 1:
        return None
    pair = extract(text, names)
    if pair is not None:
        guess = ranked if ranked is not None else router().rank(*pair)
        if "还原" in pair[0] and guess.action != "restore":
            return None
        if guess.confident:
            return guess.intent(text)
        return None
    if (re.search(r"浏览器|官网|网站|管理后台|chrome|访问|https?://", text, re.I)
            or re.fullmatch(r"打开\s*[a-zA-Z][a-zA-Z0-9-]+[。!]?", text)):
        return website(text)
    return None


def view_target(text, names):
    """Resolve a viewing request to an app only, never a claim about its contents."""
    s = "".join(unicodedata.normalize("NFKC", text).lower().split()).strip("。.!?")
    if browser_request(text):
        return None
    prefix = re.match(
        r"(?:请)?(?:帮我|给我|我想|让我)?(?:去)?(?:看一看|看看|查看|看下|看|查一下|检查|打开|开|调出|进入|读一下)"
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
