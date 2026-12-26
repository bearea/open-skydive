"""Read native Doubao ASR hints from a disposable snapshot outside the Brain."""

import json
import shutil
import subprocess
import tempfile
import threading
import time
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
