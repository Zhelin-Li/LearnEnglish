"""
Recitation engine — IELTS Reading 7.5+ Active Recall & Context Blind-Reading.

  • Parse & edit Words.md markdown tables
  • Plan daily sessions: all due reviews (no cap) + dynamic new words up to
    DAILY_TARGET_WORDS + on-demand +20 extra batches
  • Record 3-tier fluency verdicts ("easy" / "hard" / "forgot") with
    one-verdict-per-day rollback semantics and SRS scheduling
"""

from __future__ import annotations

import json
import os
import re
import time
from dataclasses import dataclass, field
from datetime import date, timedelta

# ── Model ─────────────────────────────────────────────────────────


@dataclass
class WordEntry:
    word: str
    translation: str
    section: int = 0
    line_no: int = 0
    col: int = 0


@dataclass
class Section:
    number: int
    words: list[WordEntry] = field(default_factory=list)


# ── File I/O ──────────────────────────────────────────────────────

_REPLACE_RETRY_DELAYS = (0.05, 0.1, 0.2, 0.4, 0.8, 1.5)


def _write_text(path: str, text: str) -> None:
    """Atomic temp-file write + rename with backoff for Windows cloud-sync locks."""
    if parent := os.path.dirname(path):
        os.makedirs(parent, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    for delay in _REPLACE_RETRY_DELAYS:
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            time.sleep(delay)
    os.replace(tmp, path)


def load_json(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return {}


def save_json(path: str, data: dict) -> None:
    _write_text(path, json.dumps(data, ensure_ascii=False, indent=2))


# ── Parsing ───────────────────────────────────────────────────────

_SECTION_RE = re.compile(r"^##\s+Section\s+(\d+)", re.IGNORECASE)
_LEGACY_MARK_RE = re.compile(r"^(?:-\s*)+")


def _cell_word(cell: str) -> str:
    return _LEGACY_MARK_RE.sub("", cell.strip()).strip()


def is_valid_cell(text: str, max_len: int) -> bool:
    return 0 < len(text) <= max_len and not any(c in text for c in "|\r\n")


def _parse_sections(lines: list[str]) -> list[Section]:
    sections: list[Section] = []
    current: Section | None = None

    for i, line in enumerate(lines):
        if m := _SECTION_RE.match(line.strip()):
            current = Section(number=int(m.group(1)))
            sections.append(current)
            continue
        if current is None or "|" not in line:
            continue

        cells = [c.strip() for c in line.split("|")[1:-1]]
        if len(cells) < 4 or cells[0].lower() == "word" or set(cells[0]) <= set("-: "):
            continue

        for col in (0, 1):
            word = _cell_word(cells[col * 2]) if cells[col * 2] else ""
            if word:
                current.words.append(WordEntry(
                    word=word, translation=cells[col * 2 + 1],
                    section=current.number, line_no=i, col=col,
                ))
    return sections


def load_sections(path: str) -> list[Section]:
    # Intentionally propagates FileNotFoundError so multi-device sync fails
    # fast instead of creating an empty Words.md before the synced dir is ready.
    with open(path, encoding="utf-8") as f:
        return _parse_sections(f.read().splitlines())


def find_word(sections: list[Section], word: str) -> WordEntry | None:
    target = word.strip().lower()
    return next(
        (e for s in sections for e in s.words if e.word.lower() == target),
        None,
    )


# ── Spaced repetition (SRS) ───────────────────────────────────────

SRS_LADDER = (1, 3, 7, 15, 30, 60, 120)
VALID_RATINGS = ("easy", "hard", "forgot")


def normalize_rating(rating) -> str:
    if isinstance(rating, bool):
        return "easy" if rating else "forgot"
    val = str(rating or "").strip().lower()
    return val if val in VALID_RATINGS else "forgot"


def srs_update(srs: dict, word: str, rating: str | bool, today: str) -> None:
    """easy -> climb ladder; hard -> 1-3d; forgot -> 1d + lapsed flag."""
    r = normalize_rating(rating)
    key = word.lower()
    cur = int((srs.get(key) or {}).get("interval", 0))
    if r == "easy":
        interval = next((i for i in SRS_LADDER if i > cur), SRS_LADDER[-1])
    elif r == "hard":
        interval = 1 if cur <= 1 else min(3, cur)
    else:
        interval = SRS_LADDER[0]
    rec: dict = {
        "interval": interval,
        "due": (date.fromisoformat(today) + timedelta(days=interval)).isoformat(),
    }
    if r == "forgot":
        rec["lapsed"] = True
    srs[key] = rec


def due_words(sections: list[Section], srs: dict, today: str) -> list[WordEntry]:
    due = [
        (rec["due"], w) for s in sections for w in s.words
        if (rec := srs.get(w.word.lower())) and rec.get("due", "") <= today
    ]
    due.sort(key=lambda pair: pair[0])
    return [w for _, w in due]


# ── Session planning ──────────────────────────────────────────────

QueueItem = tuple[WordEntry, str]

DAILY_TARGET_WORDS = 60
MAX_NEW_WORDS_PER_DAY = 40
EXTRA_NEW_BATCH = 20


def _normalize_quiz(quiz: str) -> str:
    return "context" if quiz in ("context", "dictation") else "recall"


def _review_quiz(w: WordEntry, srs: dict) -> str:
    return "context" if (srs.get(w.word.lower()) or {}).get("lapsed") else "recall"


def _serialize(queue: list[QueueItem]) -> list[list]:
    return [[w.word, quiz] for w, quiz in queue]


def _rebuild_queue(
    raw_queue: list,
    by_word: dict[str, WordEntry],
    *cursors: int,
) -> tuple[list[QueueItem], list[int]]:
    """Rebuild serialized [word, quiz] rows against current Words.md while
    adjusting any saved cursor positions if deleted words were dropped."""
    queue: list[QueueItem] = []
    adjusted = [0] * len(cursors)
    for pos, item in enumerate(raw_queue):
        if not isinstance(item, list) or len(item) < 2:
            continue
        w = by_word.get(str(item[0]).lower())
        if w is None:
            continue
        for ci, cur in enumerate(cursors):
            if pos < cur:
                adjusted[ci] += 1
        queue.append((w, _normalize_quiz(item[1])))
    return queue, [min(c, len(queue)) for c in adjusted]


def _take_unseen(sections: list[Section], srs: dict, excluded: set[str],
                 limit: int) -> list[WordEntry]:
    picked: list[WordEntry] = []
    if limit <= 0:
        return picked
    for s in sections:
        for w in s.words:
            key = w.word.lower()
            if key not in srs and key not in excluded:
                excluded.add(key)
                picked.append(w)
                if len(picked) >= limit:
                    return picked
    return picked


def count_unseen_words(sections: list[Section], srs: dict,
                       state: dict | None = None) -> int:
    queued = {
        str(item[0]).lower()
        for item in (state.get("queue", []) if state else [])
        if isinstance(item, list) and item
    }
    return sum(
        1 for s in sections for w in s.words
        if w.word.lower() not in srs and w.word.lower() not in queued
    )


def batch_counts(state: dict, review: bool = False) -> dict:
    """Return {easy, hard, forgot} counts for the active batch or review pass."""
    queue = state.get("review_queue", []) if review else state.get("queue", [])
    bstart = 0 if review else max(0, min(int(state.get("batch_start", 0)), len(queue)))
    verdicts = state.get("verdicts") or {}
    if not verdicts and not review and bstart == 0:
        return dict(state.get("counts") or {
            "easy": 0, "hard": 0, "forgot": state.get("missed", 0),
        })
    counts = {"easy": 0, "hard": 0, "forgot": 0}
    seen: set[str] = set()
    for item in queue[bstart:]:
        if not isinstance(item, list) or not item:
            continue
        key = str(item[0]).lower()
        if key not in seen:
            seen.add(key)
            if (r := (verdicts.get(key) or {}).get("rating")) in counts:
                counts[r] += 1
    return counts


def daily_session(sections: list[Section], state: dict, today: str,
                  srs: dict) -> tuple[list[QueueItem], dict, int]:
    """Same day -> resume saved queue (+ any newly due words);
    New day  -> all due reviews + unseen words up to DAILY_TARGET_WORDS."""
    if state.get("date") == today and state.get("queue"):
        by_word = {w.word.lower(): w for s in sections for w in s.words}
        queue, (idx, bstart) = _rebuild_queue(
            state["queue"], by_word,
            max(0, int(state.get("idx", 0))),
            max(0, int(state.get("batch_start", 0))),
        )
        queued = {w.word.lower() for w, _ in queue}
        for w in due_words(sections, srs, today):
            if (key := w.word.lower()) not in queued:
                queued.add(key)
                queue.append((w, _review_quiz(w, srs)))
        state["queue"] = _serialize(queue)
        state["idx"] = idx
        state["batch_start"] = min(bstart, idx)
        state.setdefault("counts", {"easy": 0, "hard": 0, "forgot": state.get("missed", 0)})
        return queue, state, idx

    review = due_words(sections, srs, today)
    seen = {w.word.lower() for w in review}
    budget = min(MAX_NEW_WORDS_PER_DAY, max(0, DAILY_TARGET_WORDS - len(review)))
    fresh = _take_unseen(sections, srs, seen, budget)

    queue = [(w, _review_quiz(w, srs)) for w in review] + [(w, "recall") for w in fresh]
    new_state = {
        "date": today,
        "last_section": fresh[-1].section if fresh else state.get("last_section"),
        "new_section_date": today if fresh else state.get("new_section_date"),
        "queue": _serialize(queue),
        "idx": 0,
        "batch_start": 0,
        "missed": 0,
        "counts": {"easy": 0, "hard": 0, "forgot": 0},
        "verdicts": {},
    }
    return queue, new_state, 0


def review_session(sections: list[Section], state: dict) -> list[QueueItem]:
    """Extra same-day pass: context blind-reading for words rated forgot/hard."""
    struggled = {
        k for k, v in state.get("verdicts", {}).items()
        if isinstance(v, dict) and v.get("rating") in ("forgot", "hard")
    }
    seen: set[str] = set()
    return [
        (w, "context") for s in sections for w in s.words
        if (k := w.word.lower()) in struggled and not (k in seen or seen.add(k))
    ]


def load_active_session(sections: list[Section], state: dict, today: str,
                        srs: dict) -> tuple[list[QueueItem], dict, int, bool]:
    """Return (queue, state, idx, is_review) for today's active or review pass."""
    queue, state, idx = daily_session(sections, state, today, srs)
    if not queue or idx < len(queue):
        return queue, state, idx, False

    raw_rq = state.get("review_queue")
    saved_ridx = max(0, int(state.get("review_idx", 0)))
    if raw_rq and saved_ridx < len(raw_rq):
        by_word = {w.word.lower(): w for s in sections for w in s.words}
        r_queue, (r_idx,) = _rebuild_queue(raw_rq, by_word, saved_ridx)
        if r_idx < len(r_queue):
            state["review_queue"] = _serialize(r_queue)
            state["review_idx"] = r_idx
            return r_queue, state, r_idx, True

    r_queue = review_session(sections, state)
    state["review_queue"] = _serialize(r_queue)
    state["review_idx"] = 0
    return r_queue, state, 0, True


def append_extra_new_words(sections: list[Section], state: dict, today: str,
                           srs: dict, count: int = EXTRA_NEW_BATCH) -> tuple[list[QueueItem], dict, int]:
    """Append up to `count` unseen words as a fresh batch after finishing queue."""
    queue, state, idx = daily_session(sections, state, today, srs)
    if idx < len(queue):
        return queue, state, idx

    added = _take_unseen(sections, srs, {w.word.lower() for w, _ in queue}, count)
    if added:
        state["batch_start"] = len(queue)
        queue.extend((w, "recall") for w in added)
        state["queue"] = _serialize(queue)
        state["last_section"] = added[-1].section
        state["new_section_date"] = today
        state.pop("review_queue", None)
        state.pop("review_idx", None)
    return queue, state, idx


# ── Recording answers ─────────────────────────────────────────────

def record_answer(state: dict, srs: dict,
                  entry: WordEntry, rating: str | bool, today: str) -> None:
    """Apply one fluency verdict with one-verdict-per-day rollback semantics."""
    r = normalize_rating(rating)
    verdicts = state.setdefault("verdicts", {})
    counts = state.setdefault("counts", {"easy": 0, "hard": 0, "forgot": 0})
    key = entry.word.lower()
    rec = verdicts.get(key)
    if rec is None:
        rec = verdicts[key] = {"srs": srs.get(key), "rating": None}
    else:
        prev = rec.get("rating")
        if prev is None and "known" in rec:
            prev = "easy" if rec["known"] else "forgot"
            rec["rating"] = prev
        if prev == r:
            return
        if prev in counts:
            counts[prev] = max(0, counts[prev] - 1)
        if rec.get("srs") is None:
            srs.pop(key, None)
        else:
            srs[key] = dict(rec["srs"])

    rec["rating"] = r
    counts[r] = counts.get(r, 0) + 1
    state["missed"] = counts.get("forgot", 0)
    srs_update(srs, entry.word, r, today)


def apply_session_answer(
    sections: list[Section],
    state: dict,
    srs: dict,
    *,
    word: str,
    rating: str | bool,
    raw_idx,
    today: str,
) -> dict:
    """Process one answer in either the daily queue or the extra review run."""
    main_queue = state.get("queue", [])
    review = bool(main_queue) and int(state.get("idx", 0)) >= len(main_queue)
    if review and "review_queue" not in state:
        state["review_queue"] = _serialize(review_session(sections, state))
        state["review_idx"] = 0

    q_key, i_key = ("review_queue", "review_idx") if review else ("queue", "idx")
    active_queue = state.setdefault(q_key, [])
    cur_idx = int(state.get(i_key, 0))
    try:
        pos = int(raw_idx)
    except (TypeError, ValueError):
        pos = cur_idx

    valid = (cur_idx <= pos < len(active_queue)
             and active_queue[pos][0].lower() == word.strip().lower())
    if valid:
        if (entry := find_word(sections, word)) is not None:
            record_answer(state, srs, entry, rating, today)
        state[i_key] = min(max(cur_idx, pos + 1), len(active_queue))
    idx = state[i_key]

    bcounts = batch_counts(state, review=review)
    return {
        "idx": idx,
        "batch_start": 0 if review else int(state.get("batch_start", 0)),
        "missed": 0 if review else bcounts.get("forgot", 0),
        "counts": bcounts,
        "review_available": bool(review_session(sections, state)) if idx >= len(active_queue) else False,
    }


def requeue_duplicate_word(state: dict, srs: dict,
                           entry: WordEntry, today: str) -> None:
    if state.get("date") == today:
        record_answer(state, srs, entry, "forgot", today)
    else:
        srs_update(srs, entry.word, "forgot", today)


# ── Editing & appending table rows ────────────────────────────────

MAX_SECTION_WORDS = 44
_TABLE_HEADER = (
    "| Word                 | Translation            | Word         | Translation       |",
    "| -------------------- | ---------------------- | ------------ | ----------------- |",
)


def _pad_cell(content: str, old_cell: str) -> str:
    return " " + content + " " * max(1, len(old_cell) - 1 - len(content))


def _fmt_cell(c: str, w: int) -> str:
    s = f" {c}"
    return s.ljust(w) if len(s) < w else s + " "


def _fmt_row(cells: list[str], widths: list[int]) -> str:
    return "|" + "|".join(_fmt_cell(c, w) for c, w in zip(cells, widths)) + "|"


def update_cells(path: str, entry: WordEntry, *,
                 word: str | None = None,
                 translation: str | None = None) -> bool:
    with open(path, encoding="utf-8") as f:
        lines = f.read().splitlines()

    if entry.line_no >= len(lines):
        return False
    parts = lines[entry.line_no].split("|")
    wi, ti = 1 + entry.col * 2, 2 + entry.col * 2
    if ti >= len(parts) - 1 or _cell_word(parts[wi]) != entry.word:
        return False

    if word is not None:
        parts[wi] = _pad_cell(word, parts[wi])
        entry.word = word
    if translation is not None:
        parts[ti] = _pad_cell(translation, parts[ti])
        entry.translation = translation

    lines[entry.line_no] = "|".join(parts)
    _write_text(path, "\n".join(lines) + "\n")
    return True


def update_word_entry(
    words_path: str,
    entry: WordEntry,
    *,
    word: str,
    translation: str,
    state: dict | None = None,
    srs: dict | None = None,
    examples: dict | None = None,
    paraphrases: dict | None = None,
) -> bool:
    """Update a word/translation in Words.md and migrate all keyed stores."""
    old_key, new_key = entry.word.lower(), word.lower()
    if not update_cells(words_path, entry, word=word, translation=translation):
        return False

    if new_key != old_key:
        for store in (srs, paraphrases):
            if store is not None and old_key in store:
                store[new_key] = store.pop(old_key)
        if examples is not None:
            examples.pop(old_key, None)
        if state is not None:
            for q_name in ("queue", "review_queue"):
                for item in state.get(q_name, []):
                    if isinstance(item, list) and item and item[0].lower() == old_key:
                        item[0] = word
            verdicts = state.get("verdicts")
            if isinstance(verdicts, dict) and old_key in verdicts:
                verdicts[new_key] = verdicts.pop(old_key)
    return True


def append_word(path: str, word: str, translation: str) -> int:
    """Append a word to the last section's table (starting a new section when full)."""
    try:
        with open(path, encoding="utf-8") as f:
            lines = f.read().splitlines()
    except FileNotFoundError:
        lines = []

    sec_idx = max((i for i, ln in enumerate(lines) if _SECTION_RE.match(ln.strip())), default=None)
    if sec_idx is None:
        lines += ["## Section 1", "", *_TABLE_HEADER]
        sec_idx = len(lines) - 4

    tbl = [i for i in range(sec_idx + 1, len(lines)) if lines[i].lstrip().startswith("|")]
    sep_i = next((i for i in tbl if set(lines[i]) <= set("|-: ")), None)
    if not tbl or sep_i is None:
        insert_at = sec_idx + 1
        lines[insert_at:insert_at] = ["", *_TABLE_HEADER]
        tbl, sep_i = [insert_at + 1, insert_at + 2], insert_at + 2

    widths = [len(p) for p in lines[sep_i].split("|")[1:-1]]
    sections = _parse_sections(lines)
    count = len(sections[-1].words) if sections else 0
    last_num = sections[-1].number if sections else 1

    if count >= MAX_SECTION_WORDS:
        num = last_num + 1
        lines += [
            "", f"## Section {num}", "",
            lines[tbl[0]], lines[sep_i],
            _fmt_row([word, translation, "", ""], widths),
        ]
    else:
        num = last_num
        last_row_i = tbl[-1]
        cells = [c.strip() for c in lines[last_row_i].split("|")[1:-1]]
        if last_row_i == sep_i or (len(cells) >= 3 and cells[2]):
            lines.insert(last_row_i + 1, _fmt_row([word, translation, "", ""], widths))
        else:
            parts = lines[last_row_i].split("|")
            while len(parts) < 6:
                parts.insert(-1, "")
            parts[3] = _fmt_cell(word, widths[2])
            parts[4] = _fmt_cell(translation, widths[3])
            lines[last_row_i] = "|".join(parts)

    _write_text(path, "\n".join(lines) + "\n")
    return num
