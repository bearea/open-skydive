"""Read Doubao IME common phrases on demand, outside the Brain process."""

import json
import re
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path.home() / "Library/Application Support/DoubaoIme/EngineUserDictAccounts"
OPT_IN = Path.home() / "Library/Application Support/Local Skydive/Doubao/share-common-phrases"
HELPER = Path(__file__).with_name("DoubaoPhraseReader")


def short_phrases(words):
    # Only short vocabulary hints. Avoid sending multiline templates, URLs,
    # email addresses, long digit sequences and likely tokens as vocabulary.
    if not isinstance(words, list):
        raise ValueError("invalid phrase list")
    return tuple(
        dict.fromkeys(
            word.strip()
            for word in words
            if isinstance(word, str)
            and re.fullmatch(r"[\w .·+&-]{1,48}", word)
            and word.strip()
            and not re.search(r"\d{7,}|[a-zA-Z0-9_]{23,}", word)
        )
    )[:256]


def stamp(folder):
    files = []
    for path in folder.iterdir():
        if path.name in {"LOCK", "LOG", "LOG.old"}:
            continue
        if path.is_symlink() or not path.is_file():
            raise ValueError("unexpected database entry")
        stat = path.stat()
        files.append((path.name, stat.st_ino, stat.st_size, stat.st_mtime_ns))
    return sorted(files)


def read_snapshot(folder, files):
    with tempfile.TemporaryDirectory(prefix="skydive-phrases-") as temp:
        dest = Path(temp) / "snapshot" / "engine_storage.leveldb"
        dest.mkdir(parents=True)
        for name, *_ in files:
            shutil.copyfile(folder / name, dest / name, follow_symlinks=False)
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
        return short_phrases(json.loads(result.stdout))


class PhraseCache:
    """One memory-only cache per Brain. Never poll an idle microphone."""

    def __init__(self):
        self.lock = threading.Lock()
        self.reset()

    def reset(self):
        self.key = None
        self.words = ()
        self.next_check = 0
        self.opt_in = None

    def current(self):
        with self.lock:
            try:
                # A disabled or re-enabled switch always invalidates the cache.
                consent = OPT_IN.stat().st_mtime_ns
            except OSError:
                self.reset()
                return ()
            try:
                if self.opt_in != consent:
                    self.reset()
                    self.opt_in = consent
                now = time.monotonic()
                if now < self.next_check:
                    return self.words
                self.words = self._refresh()
                self.next_check = now + 3600
                return self.words
            except (OSError, ValueError, subprocess.SubprocessError):
                # A broken reader must not delay every voice command.
                self.key = None
                self.words = ()
                self.next_check = now + 30
                return ()

    def _refresh(self):
        # Never guess or combine vocabularies when several users exist.
        folders = list(ROOT.glob("*/engine_storage.leveldb"))
        if len(folders) != 1 or not HELPER.is_file():
            raise ValueError("no unique phrase source")
        folder = folders[0]
        if folder.is_symlink() or folder.parent.is_symlink():
            raise ValueError("unexpected link")
        for _ in range(2):
            try:
                files = stamp(folder)
                key = (folder, files)
                if self.key == key:
                    return self.words
                words = read_snapshot(folder, files)
                if stamp(folder) == files and OPT_IN.stat().st_mtime_ns == self.opt_in:
                    self.key = key
                    return words
            except OSError:
                continue
        raise OSError("dictionary changed during read")


phrases = PhraseCache()
