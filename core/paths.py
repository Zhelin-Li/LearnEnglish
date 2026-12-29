"""Single source of truth for Data/ file locations.

Resolution order (first hit wins):
  1. LEARNENGLISH_DATA_DIR environment variable
  2. data_dir.txt in the repo root — one line, absolute path to the data
     folder (per-machine, gitignored, so each OS can have its own path)
  3. Data/ inside the repo (fallback)
"""

from __future__ import annotations

import contextlib
import hashlib
import os
import tempfile
import threading

try:
    import fcntl
except ImportError:  # pragma: no cover - Windows
    fcntl = None  # type: ignore[assignment]
    import msvcrt  # type: ignore[import-not-found]

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _resolve_data_dir() -> str:
    env = os.environ.get("LEARNENGLISH_DATA_DIR", "").strip()
    if env:
        return env
    config = os.path.join(_REPO_ROOT, "data_dir.txt")
    if os.path.isfile(config):
        with open(config, encoding="utf-8") as f:
            path = f.read().strip()
        if path:
            return path
    return os.path.join(_REPO_ROOT, "Data")


DATA_DIR = _resolve_data_dir()
WORDS_PATH = os.path.join(DATA_DIR, "Words.md")
STATE_PATH = os.path.join(DATA_DIR, "progress.json")
SRS_PATH = os.path.join(DATA_DIR, "srs.json")
EXAMPLES_PATH = os.path.join(DATA_DIR, "examples.json")
PARAPHRASES_PATH = os.path.join(DATA_DIR, "paraphrases.json")

_thread_lock = threading.Lock()
_LOCK_HASH = hashlib.sha1(
    os.path.normcase(os.path.abspath(DATA_DIR)).encode("utf-8")
).hexdigest()[:12]
# Keep the lock file in the OS temp dir so we never pollute a cloud-synced
# DATA_DIR or create DATA_DIR prematurely before sync is mounted.
_LOCK_FILE = os.path.join(tempfile.gettempdir(), f"learnenglish-{_LOCK_HASH}.lock")


@contextlib.contextmanager
def data_lock():
    """Serialize Data/ reads and writes across threads and local CLI tools."""
    with _thread_lock:
        with open(_LOCK_FILE, "a+b") as fh:
            if fcntl is not None:
                fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
            else:  # pragma: no cover - Windows
                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_LOCK, 1)
            try:
                yield
            finally:
                if fcntl is not None:
                    fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
                else:  # pragma: no cover - Windows
                    fh.seek(0)
                    msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
