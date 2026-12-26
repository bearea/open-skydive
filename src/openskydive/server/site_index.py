"""Process-local Chrome index. Publish complete snapshots, never modify Chrome files."""
import json
import re
import sqlite3
import threading
import unicodedata
from collections import defaultdict
from contextlib import closing
from dataclasses import dataclass
from functools import lru_cache
from urllib.parse import unquote, urlsplit

REFRESH_SECONDS = 60


def normalize(s):
    return "".join(unicodedata.normalize("NFKC", s).casefold().split())


def tokens(s):
    return set(re.findall(r"(?=([一-鿿]{2}))", s)) | set(re.findall("[a-z0-9]+", s))


def destination(url):
    from .navigation import safe

    try:
        u = urlsplit(url)
        if u.username is not None or u.scheme not in ("http", "https"):
            return None
        # Don't replay session parameters, one-time links or action endpoints.
        route = u.fragment.split("?")[0] if u.fragment.startswith("/") else ""
        path = u.path or "/"
        if re.search(r"(?:^|/)(?:logout|sign[-_]?out|delete|oauth2?|callback|reset[-_]?password|unsubscribe|auth)(?:/|$)"
                     r"|[a-zA-Z0-9_-]{48,}", unquote(path + "/" + route), re.I):
            return None
        result = u._replace(path=path, query="", fragment=route).geturl()
        return result if safe(result) else None
    except (ValueError, TypeError):
        return None


@dataclass(frozen=True)
class Page:
    title: str
    url: str
    saved: bool
    visits: int
    last: int
    host: str
    path: str
    key: str


def sources(profile):
    from .navigation import bookmarks

    if (profile / "Bookmarks").is_file():
        data = json.loads((profile / "Bookmarks").read_text())
        for root in data["roots"].values():
            for title, url in bookmarks(root):
                yield title, url, True, 0, 0
    history = profile / "History"
    if history.is_file():
        # Chrome can hold an exclusive lock. The source signature is rechecked
        # before publishing, so a concurrent write never replaces a good index.
        with closing(sqlite3.connect(history.as_uri() + "?immutable=1", uri=True)) as db:
            cols = {r[1] for r in db.execute("PRAGMA table_info(urls)")}
            visits = "visit_count" if "visit_count" in cols else "1"
            for title, url, count, last in db.execute(
                    f"SELECT title,url,{visits},last_visit_time FROM urls WHERE hidden=0"):
                yield title or "", url, False, count or 0, last or 0


class Snapshot:
    def __init__(self, profiles):
        self.pages = []
        self.by_word = defaultdict(list)
        self.counts = [0, 0]
        merged = {}
        for profile in profiles:
            for title, raw, saved, visits, last in sources(profile):
                self.counts[int(saved)] += 1
                url = destination(raw)
                if not url:
                    continue
                key = (title[:180], url)
                old = merged.get(key, (False, 0, 0))
                merged[key] = (old[0] or saved, old[1] + visits, max(last, old[2]))
        for (title, url), (saved, visits, last) in merged.items():
            u = urlsplit(url)
            path = unquote(u.path + u.fragment).casefold()
            page = Page(title, url, saved, visits, last, u.hostname, path, normalize(title))
            for term in tokens(page.key + " " + page.host + " " + path):
                self.by_word[term].append(len(self.pages))
            self.pages.append(page)

    def find(self, text):
        ids = set()
        for word in tokens(normalize(text)):
            ids.update(self.by_word.get(word, ()))
        return [self.pages[i] for i in sorted(ids)]


class Index:
    def __init__(self, profile):
        self.profile = profile
        self.signature = None
        self.snapshot = None
        self.lock = threading.Lock()
        self.started = False

    def signature_now(self):
        profiles = [self.profile]
        if self.profile.name == "Default":
            profiles += sorted(p for p in self.profile.parent.glob("Profile [0-9]*") if p.is_dir())
        stats = []
        for profile in profiles:
            for name in ("History", "History-wal", "History-journal", "Bookmarks"):
                try:
                    st = (profile / name).stat()
                    stats.append((profile, name, st.st_ino, st.st_size, st.st_mtime_ns))
                except FileNotFoundError:
                    pass
        return profiles, stats

    def refresh(self):
        with self.lock:
            try:
                for _ in range(2):
                    stamp = self.signature_now()
                    if stamp == self.signature:
                        return False
                    new = Snapshot(stamp[0])
                    if stamp == self.signature_now():
                        self.snapshot = new
                        self.signature = stamp
                        return True
            except (OSError, sqlite3.Error, ValueError, KeyError, TypeError):
                pass  # keep the previous snapshot and retry on the next tick
            return False

    def watch(self):
        with self.lock:
            if self.started:
                return
            self.started = True

        def update():
            timer = threading.Event()
            while True:
                self.refresh()
                timer.wait(REFRESH_SECONDS)

        threading.Thread(target=update, daemon=True, name="Chrome index").start()

    def read(self):
        if self.snapshot is None:
            self.refresh()
        return self.snapshot or Snapshot([])


@lru_cache(maxsize=4)
def index(profile):
    return Index(profile)


@lru_cache(maxsize=128)
def english_label(label):
    from .local_planner import planner, progress
    progress.get()("Qwen3-0.6B · 匹配页面路径")
    from mlx_lm import generate
    from mlx_lm.sample_utils import make_sampler

    model = planner()
    prompt = model.tokens([{"role": "system", "content": "Translate the Chinese page name into English. "
                            "Output only the English translation without explanations."},
                           {"role": "user", "content": label}], True)
    result = generate(model.model, model.tokenizer, prompt=prompt, max_tokens=20, sampler=make_sampler(temp=0))
    return re.sub(r"[^a-z0-9]", "", result.lower())


def page_for(query, snapshot):
    """Rank complete matches. Never manufacture a URL from a translation."""
    key = re.sub(r"(?:的)?(?:网站|官网|首页|页面|网页)$", "", normalize(query))
    if len(key) < 2:
        return None
    pages = snapshot.find(key)
    matches = []
    for p in pages:
        brand = p.host.removeprefix("www.").split(".")[0]
        home = p.path == "/"
        score = 0
        if key == brand and home:
            score = 10
        elif key == p.key:
            score = 9
        elif p.key.startswith(key) and home and (p.host.startswith("www.") or p.host.count(".") == 1):
            score = 8
        elif len(key) >= 3 and (key in p.key or key in p.path):
            score = 6 if p.key.startswith(key) else 5
        elif key.startswith(brand) and len(brand) > 1:
            tail = key[len(brand):].lstrip("的")
            if not tail or tail in ("后台", "管理后台", "管理平台"):
                score = 7 if p.saved else 6 if home else 0
            elif tail in p.key or tail in p.path:
                score = 8
        if score:
            matches.append((score, p))
    if not matches:
        # Split a known host/title prefix from the page name. Translate only
        # the remainder and require a whole matching path segment.
        for cut in range(len(key) - 2, 1, -1):
            prefix, label = key[:cut], key[cut:].lstrip("的")
            if not re.fullmatch(r"[一-鿿]{2,12}", label):
                continue
            group = [p for p in pages if p.path != "/" and (p.key.startswith(prefix)
                     or p.host.removeprefix("www.").split(".")[0] == prefix)]
            if not group:
                continue
            for n in range(len(label) - 2, 1, -1):
                if any(p.key.startswith(label[:n]) for p in group):
                    label = label[n:].lstrip("的")
                    break
            slug = english_label(label)
            if len(slug) >= 3:
                matches = [(7, p) for p in group if slug in
                           [re.sub("[^a-z0-9]", "", seg) for seg in p.path.split("/")]]
            if matches:
                break
    if not matches:
        return None
    matches.sort(key=lambda x: (x[0], x[1].saved, x[1].visits, x[1].last), reverse=True)
    return matches[0][1]
