"""Read native Doubao ASR hints from a disposable snapshot outside the Brain."""

import json
import re
import shutil
import subprocess
import tempfile
import threading
import time
import unicodedata
from pathlib import Path

ROOT = Path.home() / "Library/Application Support/DoubaoIme/EngineUserDictAccounts"
HELPER = Path(__file__).with_name("DoubaoPhraseReader")


def native_hints(items):
    # Preserve the native list, order and classification. Only ASR fields
    # belong in the request, never include arbitrary dictionary metadata.
    if not isinstance(items, list):
        raise ValueError("invalid ASR hints")
    hints = []
    for item in items:
        if not isinstance(item, dict):
            continue
        word, kind = item.get("word"), item.get("class")
        if not isinstance(word, str) or not word or not isinstance(kind, str):
            continue
        hint = {"word": word, "class": kind}
        if type(item.get("frequency")) is int:
            hint["frequency"] = item["frequency"]
        hints.append(hint)
    return tuple(hints)


# Restrict local repair to a complete, reversible application command.
# Never edit free dictation, multi-step text, URLs or a known application.
_TONES = dict.fromkeys(map(ord, "\u0304\u0301\u030c\u0300"))
_APP = re.compile(
    r"(?:请|麻烦)?(?:帮我|给我)?(?:打开|启动|切换到|切到|唤起|收起|隐藏|最小化|恢复)"
    r"(?:一下)?[ \t]*(?P<name>[一-鿿]{2,10})[ \t]*[。.!！]?"
)


def _reading(word):
    from Foundation import NSString, NSStringTransformMandarinToLatin

    latin = NSString.stringWithString_(word).stringByApplyingTransform_reverse_(
        NSStringTransformMandarinToLatin, False
    )
    if not latin:
        return None
    # Strip tone marks, retaining syllable boundaries and distinctions like ü/u.
    syllables = unicodedata.normalize("NFD", latin).translate(_TONES)
    return syllables if len(syllables.split()) == len(word) else None


def repair_app(text, hints, names):
    match = _APP.fullmatch(text)
    if not match or not hints or not names:
        return text
    heard = match["name"]
    native = {item["word"] for item in hints}
    if heard in names or heard in native:
        return text
    candidates = [name for name in names if len(name) == len(heard) and re.fullmatch("[一-鿿]+", name)]
    if native.isdisjoint(candidates):
        return text
    try:
        sound = _reading(heard)
        if not sound:
            return text
        # Include all installed names in the ambiguity check, even non-hotwords.
        matches = [name for name in candidates if _reading(name) == sound]
    except Exception:
        # A missing macOS transliterator must not lose a valid ASR response.
        return text
    if len(matches) != 1 or matches[0] not in native:
        return text
    return text[:match.start("name")] + matches[0] + text[match.end("name"):]


def stamp(folder):
    files = []
    paths = [p for p in folder.iterdir() if p.name not in {"LOCK", "LOG", "LOG.old"}]
    learned = folder.parent / "usr.dat"
    if learned.exists():
        paths.append(learned)
    for path in paths:
        if path.is_symlink() or not path.is_file():
            raise ValueError("unexpected database entry")
        stat = path.stat()
        files.append((path.relative_to(folder.parent), stat.st_ino, stat.st_size, stat.st_mtime_ns))
    return sorted(files)


def read_snapshot(folder, files):
    with tempfile.TemporaryDirectory(prefix="skydive-phrases-") as temp:
        dest = Path(temp) / "snapshot"
        (dest / folder.name).mkdir(parents=True)
        for name, *_ in files:
            shutil.copyfile(folder.parent / name, dest / name, follow_symlinks=False)
            if (dest / name).is_symlink():
                raise ValueError("unexpected link")
        if stamp(folder) != files:
            raise OSError("dictionary changed during copy")
        result = subprocess.run(
            [str(HELPER)],
            cwd=temp,
            env={"HOME": temp, "CFFIXED_USER_HOME": temp, "TMPDIR": temp + "/"},
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            check=True,
            timeout=1.5,
        )
        return native_hints(json.loads(result.stdout))


class PhraseCache:
    """Validate both dictionaries on each utterance. Cache only in memory."""

    def __init__(self):
        self.lock = threading.Lock()
        self.key = None
        self.words = ()
        self.retry_after = 0
        self.backoff = 1

    def current(self):
        with self.lock:
            try:
                folders = list(ROOT.glob("*/engine_storage.leveldb"))
                if len(folders) != 1 or not HELPER.is_file():
                    raise ValueError("no unique phrase source")
                folder = folders[0]
                if folder.is_symlink() or folder.parent.is_symlink():
                    raise ValueError("unexpected link")
                for _ in range(2):
                    files = stamp(folder)
                    key = (folder, files)
                    if self.key == key:
                        if not self.retry_after or time.monotonic() < self.retry_after:
                            return self.words
                    if self.key != key:
                        self.backoff = 1
                    self.key, self.words = key, ()
                    try:
                        words = read_snapshot(folder, files)
                    except OSError:
                        continue
                    if stamp(folder) == files:
                        self.words = words
                        self.retry_after = 0
                        self.backoff = 1
                        return words
            except (OSError, ValueError, subprocess.SubprocessError):
                pass
            # No stale words. A new file stamp bypasses the retry delay.
            self.words = ()
            self.retry_after = time.monotonic() + self.backoff
            self.backoff = min(30, self.backoff * 2)
            return ()


phrases = PhraseCache()
