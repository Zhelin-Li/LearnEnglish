"""Cross-platform TTS synthesis with local MP3 disk caching.

Fallback chain:
  1. edge-tts (Microsoft Neural voice, identical on macOS / Windows / Linux)
  2. Youdao dictionary American voice over HTTPS (when WebSockets are blocked)
  3. Returns None when offline so the browser can fall back to Web Speech API
"""

from __future__ import annotations

import asyncio
import hashlib
import os
import sys
import tempfile
import threading
import urllib.parse
import urllib.request

try:
    import edge_tts
except ImportError:  # pragma: no cover
    edge_tts = None  # type: ignore[assignment]

VOICE = os.environ.get("LE_TTS_VOICE", "en-US-AvaNeural")
RATE = os.environ.get("LE_TTS_RATE", "-4%")


def _resolve_cache_dir() -> str:
    override = os.environ.get("LEARNENGLISH_TTS_CACHE_DIR", "").strip()
    if override:
        candidates = [override]
    elif os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or tempfile.gettempdir()
        candidates = [os.path.join(base, "LearnEnglish", "tts")]
    elif sys.platform == "darwin":
        candidates = [os.path.expanduser("~/Library/Caches/LearnEnglish/tts")]
    else:
        base = os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache")
        candidates = [os.path.join(base, "learnenglish", "tts")]

    candidates.append(os.path.join(tempfile.gettempdir(), "learnenglish-tts"))
    for path in candidates:
        try:
            os.makedirs(path, exist_ok=True)
            return path
        except OSError:
            continue
    return tempfile.gettempdir()


CACHE_DIR = _resolve_cache_dir()
_inflight_guard = threading.Lock()
_key_locks: dict[str, threading.Lock] = {}


def _get_key_lock(key: str) -> threading.Lock:
    with _inflight_guard:
        lock = _key_locks.get(key)
        if lock is None:
            lock = threading.Lock()
            _key_locks[key] = lock
        return lock


def _normalize(text: str) -> str:
    return " ".join(text.strip().split())


def cache_path_for(text: str) -> str:
    norm = _normalize(text)
    digest = hashlib.sha256(f"{VOICE}|{RATE}|{norm}".encode("utf-8")).hexdigest()[:24]
    return os.path.join(CACHE_DIR, f"{digest}.mp3")


async def _edge_synthesize(text: str) -> bytes:
    if edge_tts is None:
        return b""
    comm = edge_tts.Communicate(text, VOICE, rate=RATE)
    chunks: list[bytes] = []
    async for chunk in comm.stream():
        if chunk.get("type") == "audio" and chunk.get("data"):
            chunks.append(chunk["data"])
    return b"".join(chunks)


def _fetch_edge_mp3(text: str) -> bytes:
    if edge_tts is None:
        return b""
    try:
        return asyncio.run(asyncio.wait_for(_edge_synthesize(text), timeout=8.0))
    except Exception as exc:
        print(f"[tts] edge-tts failed: {exc}", file=sys.stderr)
        return b""


def _fetch_youdao_mp3(text: str) -> bytes:
    url = (
        "https://dict.youdao.com/dictvoice?type=2&audio="
        + urllib.parse.quote(text)
    )
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    try:
        with urllib.request.urlopen(req, timeout=6.0) as resp:
            ctype = resp.headers.get("Content-Type", "").lower()
            data = resp.read()
            if "audio" in ctype or data.startswith((b"ID3", b"\xff\xfb", b"\xff\xf3")):
                return data
    except Exception as exc:
        print(f"[tts] fallback failed: {exc}", file=sys.stderr)
    return b""


def synthesize_mp3(text: str) -> str | None:
    """Return path to cached MP3 for `text`, generating it on cache miss."""
    norm = _normalize(text)
    if not norm:
        return None

    target = cache_path_for(norm)
    if os.path.isfile(target) and os.path.getsize(target) > 256:
        return target

    with _get_key_lock(target):
        if os.path.isfile(target) and os.path.getsize(target) > 256:
            return target

        audio = _fetch_edge_mp3(norm)
        if len(audio) <= 256:
            audio = _fetch_youdao_mp3(norm)
        if len(audio) <= 256:
            return None

        tmp = f"{target}.{threading.get_ident()}.tmp"
        try:
            with open(tmp, "wb") as f:
                f.write(audio)
            os.replace(tmp, target)
            return target
        except OSError as exc:
            print(f"[tts] cache write failed: {exc}", file=sys.stderr)
            try:
                os.remove(tmp)
            except OSError:
                pass
            return None
