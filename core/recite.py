"""
Recitation engine — IELTS Reading 7.5+ Active Recall & Context Blind-Reading.

  • Parse Words.md sections (markdown tables)
  • Plan weekday-friendly daily sessions:
      - High-speed active recall ("recall") for vocabulary fluency (< 1.5s)
      - Sentence context blind-reading ("context") for words last rated forgot
      - Dynamic daily target balancing (fills light review days up to
        DAILY_TARGET_WORDS with unseen words, and supports on-demand +20 boosts)
  • Record 3-tier fluency verdicts ("easy" / "hard" / "forgot") with
    one-verdict-per-day rollback semantics and SRS scheduling
  • Persist progress to DATA_DIR/progress.json, SRS to DATA_DIR/srs.json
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
    line_no: int = 0      # 0-based line index in Words.md (valid when parsed)
    col: int = 0          # word-pair index within the row: 0 = left, 1 = right


@dataclass
class Section:
    number: int
    words: list[WordEntry] = field(default_factory=list)


# ── File I/O ──────────────────────────────────────────────────────

_REPLACE_RETRY_DELAYS = (0.05, 0.1, 0.2, 0.4, 0.8, 1.5)


def _write_text(path: str, text: str) -> None:
    """Write via a temp file + rename, so a crash never leaves half a file.

    Cloud-sync clients briefly lock freshly written files, which makes
    os.replace fail with PermissionError on Windows; retry with backoff so
    a single answer is never lost (and the same card is not shown again).
    """
    os.makedirs(os.path.dirname(path), exist_ok=True)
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
    """A missing file is an empty store; a corrupt one raises rather than
    being silently replaced by {} on the next save."""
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
    """Word text of a cell; legacy `-` unfamiliar marks ('- - intent') are ignored."""
    return _LEGACY_MARK_RE.sub("", cell.strip()).strip()


def is_valid_cell(text: str, max_len: int) -> bool:
    """Text that can sit in a table cell without breaking the row."""
    return 0 < len(text) <= max_len and not any(c in text for c in "|\r\n")


def _parse_sections(lines: list[str]) -> list[Section]:
    sections: list[Section] = []
    current: Section | None = None

    for i, line in enumerate(lines):
        m = _SECTION_RE.match(line.strip())
        if m:
            current = Section(number=int(m.group(1)))
            sections.append(current)
            continue
        if current is None or "|" not in line:
            continue

        cells = [c.strip() for c in line.split("|")[1:-1]]
        if len(cells) < 4:
            continue
        if cells[0].lower() == "word" or set(cells[0]) <= set("-: "):
            continue

        for col in (0, 1):
            wcell, tcell = cells[col * 2], cells[col * 2 + 1]
            if not wcell:
                continue
            word = _cell_word(wcell)
            if not word:
                continue
            current.words.append(WordEntry(
                word=word, translation=tcell,
                section=current.number, line_no=i, col=col,
            ))

    return sections


def load_sections(path: str) -> list[Section]:
    # Intentionally propagates FileNotFoundError when Words.md is missing:
    # multi-device sync relies on failing fast rather than creating an empty
    # file when the synced data directory is not ready.
    with open(path, encoding="utf-8") as f:
        lines = f.read().splitlines()
    return _parse_sections(lines)


def find_word(sections: list[Section], word: str) -> WordEntry | None:
    """Case-insensitive lookup across all sections."""
    target = word.strip().lower()
    for s in sections:
        for e in s.words:
            if e.word.lower() == target:
                return e
    return None


# ── Spaced repetition (SRS) ───────────────────────────────────────

SRS_LADDER = (1, 3, 7, 15, 30, 60, 120)
VALID_RATINGS = ("easy", "hard", "forgot")


def normalize_rating(rating) -> str:
    if isinstance(rating, bool):
        return "easy" if rating else "forgot"
    val = str(rating or "").strip().lower()
    return val if val in VALID_RATINGS else "forgot"


def srs_update(srs: dict, word: str, rating: str | bool, today: str) -> None:
    """Reschedule a word after an answer.

    easy   → climb to the next interval on SRS_LADDER (up to 120d).
    hard   → hesitant recall: stay short (1–3d) until fluent (< 1.5s).
    forgot → reset to 1d (tomorrow) and flag "lapsed" so the next review
             uses context blind-reading.
    """
    r = normalize_rating(rating)
    key = word.lower()
    rec = srs.get(key) or {}
    cur = int(rec.get("interval", 0))
    if r == "easy":
        interval = next((i for i in SRS_LADDER if i > cur), SRS_LADDER[-1])
    elif r == "hard":
        interval = 1 if cur <= 1 else min(3, cur)
    else:
        interval = SRS_LADDER[0]
    due = date.fromisoformat(today) + timedelta(days=interval)
    srs[key] = {"interval": interval, "due": due.isoformat()}
    if r == "forgot":
        srs[key]["lapsed"] = True


def due_words(sections: list[Section], srs: dict, today: str) -> list[WordEntry]:
    """Words whose SRS review is due today or earlier, most overdue first."""
    due = [
        w for s in sections for w in s.words
        if (rec := srs.get(w.word.lower())) and rec.get("due", "") <= today
    ]
    due.sort(key=lambda w: srs[w.word.lower()]["due"])
    return due


# ── Session planning ──────────────────────────────────────────────

# quiz is "recall" (bare word → active semantic recall) or
# "context" (IELTS sentence blind-reading for words last rated forgot)
QueueItem = tuple[WordEntry, str]

DAILY_TARGET_WORDS = 60
MAX_NEW_WORDS_PER_DAY = 40
EXTRA_NEW_BATCH = 20

_QUIZ_MIGRATION = {"cloze": "recall", "dictation": "context"}


def _normalize_quiz(quiz: str) -> str:
    q = _QUIZ_MIGRATION.get(quiz, quiz)
    return q if q in ("recall", "context") else "recall"


def _review_quiz(w: WordEntry, srs: dict) -> str:
    rec = srs.get(w.word.lower()) or {}
    return "context" if rec.get("lapsed") else "recall"


def _serialize(queue: list[QueueItem]) -> list[list]:
    return [[w.word, quiz] for w, quiz in queue]


def count_unseen_words(sections: list[Section], srs: dict,
                       state: dict | None = None) -> int:
    """Count words in Words.md that have neither an SRS record nor a slot in
    today's active queue."""
    queued = set()
    if state:
        for item in state.get("queue", []):
            if isinstance(item, list) and item:
                queued.add(str(item[0]).lower())
    return sum(
        1 for s in sections for w in s.words
        if w.word.lower() not in srs and w.word.lower() not in queued
    )


def batch_counts(state: dict) -> dict:
    """Return {easy, hard, forgot} counts for the active batch slice
    queue[batch_start:] so an extra +20 boost reports its own 20-word summary."""
    queue = state.get("queue", [])
    bstart = max(0, min(int(state.get("batch_start", 0)), len(queue)))
    if bstart == 0:
        return dict(state.get("counts") or {
            "easy": 0, "hard": 0, "forgot": state.get("missed", 0),
        })
    verdicts = state.get("verdicts") or {}
    counts = {"easy": 0, "hard": 0, "forgot": 0}
    seen: set[str] = set()
    for item in queue[bstart:]:
        if not isinstance(item, list) or not item:
            continue
        key = str(item[0]).lower()
        if key in seen:
            continue
        seen.add(key)
        r = (verdicts.get(key) or {}).get("rating")
        if r in counts:
            counts[r] += 1
    return counts


def daily_session(sections: list[Section], state: dict, today: str,
                  srs: dict) -> tuple[list[QueueItem], dict, int]:
    """Return (queue, state, start_idx) for today's session.

    Same day → rebuild the saved queue, append any overdue words not yet
               queued, and resume at idx.
    New day  → ALL due reviews (no cap so words never stay overdue) +
               unseen words dynamically filling up to DAILY_TARGET_WORDS
               (capped at MAX_NEW_WORDS_PER_DAY; 0 when due >= DAILY_TARGET_WORDS).
    """
    if state.get("date") == today and state.get("queue"):
        by_word = {w.word.lower(): w for s in sections for w in s.words}
        queue: list[QueueItem] = []
        queued_keys: set[str] = set()
        start_idx = 0
        bstart_idx = 0
        saved_idx = max(0, int(state.get("idx", 0)))
        saved_bstart = max(0, int(state.get("batch_start", 0)))
        for pos, item in enumerate(state["queue"]):
            if not isinstance(item, list) or len(item) < 2:
                continue
            word, quiz = item[0], _normalize_quiz(item[1])
            w = by_word.get(word.lower())
            if w is None:
                continue
            if pos < saved_idx:
                start_idx += 1
            if pos < saved_bstart:
                bstart_idx += 1
            queue.append((w, quiz))
            queued_keys.add(w.word.lower())
        for w in due_words(sections, srs, today):
            key = w.word.lower()
            if key not in queued_keys:
                queued_keys.add(key)
                queue.append((w, _review_quiz(w, srs)))
        state["queue"] = _serialize(queue)
        state["idx"] = min(start_idx, len(queue))
        state["batch_start"] = min(bstart_idx, state["idx"])
        state.setdefault("counts", {"easy": 0, "hard": 0, "forgot": state.get("missed", 0)})
        return queue, state, state["idx"]

    # ── new day ──
    all_due = due_words(sections, srs, today)

    review: list[WordEntry] = []
    seen: set[str] = set()
    for w in all_due:
        key = w.word.lower()
        if key not in seen:
            seen.add(key)
            review.append(w)

    new_budget = min(MAX_NEW_WORDS_PER_DAY,
                     max(0, DAILY_TARGET_WORDS - len(review)))
    fresh: list[WordEntry] = []
    new_section_num = state.get("last_section")
    if new_budget > 0:
        for s in sections:
            for w in s.words:
                key = w.word.lower()
                if key not in srs and key not in seen:
                    seen.add(key)
                    fresh.append(w)
                    new_section_num = s.number
                    if len(fresh) >= new_budget:
                        break
            if len(fresh) >= new_budget:
                break

    queue: list[QueueItem] = [
        (w, _review_quiz(w, srs)) for w in review
    ] + [(w, "recall") for w in fresh]

    new_state = {
        "date": today,
        "last_section": new_section_num,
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
    """Same-day extra pass: context blind-reading for words rated forgot/hard
    today (a later easy verdict replaces the earlier one)."""
    verdicts = state.get("verdicts", {})
    struggled_today = {
        k for k, v in verdicts.items()
        if isinstance(v, dict) and v.get("rating") in ("forgot", "hard")
    }

    words: list[WordEntry] = []
    seen: set[str] = set()
    for s in sections:
        for w in s.words:
            key = w.word.lower()
            if key in struggled_today and key not in seen:
                seen.add(key)
                words.append(w)
    return [(w, "context") for w in words]


def load_active_session(sections: list[Section], state: dict, today: str,
                        srs: dict) -> tuple[list[QueueItem], dict, int, bool]:
    """Return (queue, state, idx, review) for today's active or extra review run."""
    queue, state, idx = daily_session(sections, state, today, srs)
    if not queue or idx < len(queue):
        return queue, state, idx, False

    by_word = {w.word.lower(): w for s in sections for w in s.words}
    raw_rq = state.get("review_queue")
    saved_ridx = max(0, int(state.get("review_idx", 0)))
    if raw_rq and saved_ridx < len(raw_rq):
        r_queue: list[QueueItem] = []
        r_idx = 0
        for pos, item in enumerate(raw_rq):
            if not isinstance(item, list) or len(item) < 2:
                continue
            word, quiz = item[0], _normalize_quiz(item[1])
            w = by_word.get(word.lower())
            if w is None:
                continue
            if pos < saved_ridx:
                r_idx += 1
            r_queue.append((w, quiz))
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
    """Append up to `count` unseen words as a fresh batch once today's main
    queue is finished."""
    queue, state, idx = daily_session(sections, state, today, srs)
    if idx < len(queue):
        return queue, state, idx

    queued_keys = {w.word.lower() for w, _ in queue}

    added: list[WordEntry] = []
    for s in sections:
        for w in s.words:
            key = w.word.lower()
            if key not in srs and key not in queued_keys:
                queued_keys.add(key)
                added.append(w)
                state["last_section"] = s.number
                if len(added) >= count:
                    break
        if len(added) >= count:
            break

    if added:
        state["batch_start"] = len(queue)
        queue.extend((w, "recall") for w in added)
        state["queue"] = _serialize(queue)
        state["new_section_date"] = today
        state.pop("review_queue", None)
        state.pop("review_idx", None)
    return queue, state, idx


# ── Queue cursor helpers ──────────────────────────────────────────

def answer_position(raw, state: dict) -> int:
    try:
        return int(raw)
    except (TypeError, ValueError):
        return int(state.get("idx", 0))


def is_valid_answer(state: dict, pos: int, word: str) -> bool:
    queue = state.get("queue", [])
    return (int(state.get("idx", 0)) <= pos < len(queue)
            and queue[pos][0].lower() == word.strip().lower())


def advance_cursor(state: dict, pos: int) -> int:
    state["idx"] = min(max(int(state.get("idx", 0)), pos + 1),
                       len(state.get("queue", [])))
    return state["idx"]


# ── Editing table rows ────────────────────────────────────────────

def _pad_cell(content: str, old_cell: str) -> str:
    width = len(old_cell) - 1
    return " " + content + " " * max(1, width - len(content))


def update_cells(path: str, entry: WordEntry, *,
                 word: str | None = None,
                 translation: str | None = None) -> bool:
    """Rewrite one word's table row in place (word / translation)."""
    with open(path, encoding="utf-8") as f:
        lines = f.read().splitlines()

    if entry.line_no >= len(lines):
        return False
    parts = lines[entry.line_no].split("|")
    wi, ti = 1 + entry.col * 2, 2 + entry.col * 2
    if ti >= len(parts) - 1:
        return False

    if _cell_word(parts[wi]) != entry.word:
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


# ── Recording answers ─────────────────────────────────────────────

def record_answer(state: dict, srs: dict,
                  entry: WordEntry, rating: str | bool, today: str) -> None:
    """Apply one fluency verdict ("easy" / "hard" / "forgot") with
    one-verdict-per-day rollback semantics."""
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
        # roll back previous verdict
        if prev in counts:
            counts[prev] = max(0, counts[prev] - 1)
        if prev == "forgot":
            state["missed"] = max(0, state.get("missed", 0) - 1)
        if rec.get("srs") is None:
            srs.pop(key, None)
        else:
            srs[key] = dict(rec["srs"])

    # apply new verdict
    rec["rating"] = r
    counts[r] = counts.get(r, 0) + 1
    srs_update(srs, entry.word, r, today)
    if r == "forgot":
        state["missed"] = state.get("missed", 0) + 1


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

    q_key = "review_queue" if review else "queue"
    i_key = "review_idx" if review else "idx"
    active_queue = state.setdefault(q_key, [])
    cur_idx = int(state.get(i_key, 0))
    try:
        pos = int(raw_idx)
    except (TypeError, ValueError):
        pos = cur_idx

    valid = (cur_idx <= pos < len(active_queue)
             and active_queue[pos][0].lower() == word.strip().lower())
    entry = find_word(sections, word)

    if entry is not None and valid:
        record_answer(state, srs, entry, rating, today)

    if valid or pos >= cur_idx:
        state[i_key] = min(max(cur_idx, pos + 1), len(active_queue))
    idx = state[i_key]

    finished = idx >= len(active_queue)
    review_available = bool(review_session(sections, state)) if finished else False
    bcounts = batch_counts(state)
    return {
        "idx": idx,
        "batch_start": 0 if review else int(state.get("batch_start", 0)),
        "missed": 0 if review else bcounts.get("forgot", 0),
        "counts": bcounts,
        "review_available": review_available,
    }


def requeue_duplicate_word(state: dict, srs: dict,
                           entry: WordEntry, today: str) -> None:
    """Re-entering an existing word counts as forgot: review it tomorrow."""
    if state.get("date") == today:
        record_answer(state, srs, entry, "forgot", today)
    else:
        srs_update(srs, entry.word, "forgot", today)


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
    old_key = entry.word.lower()
    new_key = word.lower()
    if not update_cells(words_path, entry, word=word, translation=translation):
        return False

    if new_key != old_key:
        if srs is not None and old_key in srs:
            srs[new_key] = srs.pop(old_key)
        if examples is not None:
            examples.pop(old_key, None)
        if paraphrases is not None and old_key in paraphrases:
            paraphrases[new_key] = paraphrases.pop(old_key)
        if state is not None:
            for q_name in ("queue", "review_queue"):
                for item in state.get(q_name, []):
                    if isinstance(item, list) and item and item[0].lower() == old_key:
                        item[0] = word
            verdicts = state.get("verdicts")
            if isinstance(verdicts, dict) and old_key in verdicts:
                verdicts[new_key] = verdicts.pop(old_key)
    return True


# ── Recording new words ───────────────────────────────────────────

MAX_SECTION_WORDS = 44

_TABLE_HEADER = (
    "| Word                 | Translation            | Word         | Translation       |",
    "| -------------------- | ---------------------- | ------------ | ----------------- |",
)


def _fmt_cell(content: str, width: int) -> str:
    s = f" {content}"
    return s.ljust(width) if len(s) < width else s + " "


def append_word(path: str, word: str, translation: str) -> int:
    """Append a word to the last section's table (starting a new section
    when the last one is full). Returns the section number used."""
    try:
        with open(path, encoding="utf-8") as f:
            lines = f.read().splitlines()
    except FileNotFoundError:
        lines = []

    sec_idx = None
    for i, ln in enumerate(lines):
        if _SECTION_RE.match(ln.strip()):
            sec_idx = i

    if sec_idx is None:
        lines += ["## Section 1", "", *_TABLE_HEADER]
        sec_idx = len(lines) - 4

    tbl = [i for i in range(sec_idx + 1, len(lines)) if lines[i].lstrip().startswith("|")]
    sep_i = next((i for i in tbl if set(lines[i]) <= set("|-: ")), None)
    if not tbl or sep_i is None:
        insert_at = sec_idx + 1
        lines[insert_at:insert_at] = ["", *_TABLE_HEADER]
        tbl = [insert_at + 1, insert_at + 2]
        sep_i = insert_at + 2

    widths = [len(p) for p in lines[sep_i].split("|")[1:-1]]
    sections = _parse_sections(lines)
    count = len(sections[-1].words) if sections else 0
    last_num = sections[-1].number if sections else 1

    if count >= MAX_SECTION_WORDS:
        num = last_num + 1
        lines += [
            "", f"## Section {num}", "",
            lines[tbl[0]], lines[sep_i],
            "|" + "|".join(_fmt_cell(c, w) for c, w in
                           zip([word, translation, "", ""], widths)) + "|",
        ]
    else:
        num = last_num
        last_row_i = tbl[-1]
        cells = [c.strip() for c in lines[last_row_i].split("|")[1:-1]]
        cells += [""] * (4 - len(cells))
        if last_row_i == sep_i or cells[2]:
            row = "|" + "|".join(_fmt_cell(c, w) for c, w in
                                 zip([word, translation, "", ""], widths)) + "|"
            lines.insert(last_row_i + 1, row)
        else:
            parts = lines[last_row_i].split("|")
            while len(parts) < 6:
                parts.insert(-1, "")
            parts[3] = _fmt_cell(word, widths[2])
            parts[4] = _fmt_cell(translation, widths[3])
            lines[last_row_i] = "|".join(parts)

    _write_text(path, "\n".join(lines) + "\n")
    return num
