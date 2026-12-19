"""
LearnEnglish — local web app (IELTS Reading 7.5+ Active Recall Edition).

Run:  python app.py   (then the browser opens http://127.0.0.1:5000)

Thin Flask API over the core logic:
  • core/examples.py — AI IELTS examples & paraphrase networks (DeepSeek API)
  • core/tts.py      — cross-platform neural TTS with local MP3 cache
  • core/recite.py   — sections, recall/context sessions, 3-tier SRS

All persistent learning records (Words.md, progress.json, srs.json,
examples.json, paraphrases.json) live in DATA_DIR (see core/paths.py).
"""

from __future__ import annotations

import os
import re
import webbrowser
from concurrent.futures import ThreadPoolExecutor
from datetime import date

from flask import Flask, abort, jsonify, request, send_file

from core import recite
from core.examples import _load_api_key, generate_example, generate_paraphrase
from core.paths import (
    EXAMPLES_PATH,
    PARAPHRASES_PATH,
    SRS_PATH,
    STATE_PATH,
    WORDS_PATH,
    data_lock,
)
from core.tts import synthesize_mp3

HOST, PORT = "127.0.0.1", 5000
_ALLOWED_HOSTS = {f"{HOST}:{PORT}", f"localhost:{PORT}"}

app = Flask(__name__, static_folder="static", static_url_path="")


@app.before_request
def _local_only():
    if request.host not in _ALLOWED_HOSTS:
        abort(403)


def _json_body() -> dict:
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        abort(400)
    return body


def _parse_synonyms(raw) -> list[str]:
    if isinstance(raw, list):
        parts = [str(x).strip() for x in raw]
    else:
        parts = re.split(r"[,，;/|]+", str(raw or ""))
    out: list[str] = []
    seen: set[str] = set()
    for p in parts:
        clean = p.strip()
        if clean and clean.lower() not in seen:
            seen.add(clean.lower())
            out.append(clean[:60])
    return out[:6]


def _entry_dict(w: recite.WordEntry, quiz: str, paraphrases: dict) -> dict:
    para = paraphrases.get(w.word.lower()) or {}
    return {
        "word": w.word,
        "translation": w.translation,
        "section": w.section,
        "quiz": quiz,
        "synonyms": para.get("synonyms", []),
        "nuance": para.get("nuance", ""),
    }


# ── Recite ────────────────────────────────────────────────────────

@app.get("/api/recite/session")
def api_recite_session():
    with data_lock():
        sections = recite.load_sections(WORDS_PATH)
        state = recite.load_json(STATE_PATH)
        srs = recite.load_json(SRS_PATH)
        paraphrases = recite.load_json(PARAPHRASES_PATH)
        today = date.today().isoformat()
        queue, state, idx, review = recite.load_active_session(
            sections, state, today, srs)
        review_available = (
            bool(recite.review_session(sections, state))
            if queue and idx >= len(queue) else False
        )
        unseen_count = recite.count_unseen_words(sections, srs, state)
        bcounts = recite.batch_counts(state)
        recite.save_json(STATE_PATH, state)
    return jsonify({
        "date": today,
        "queue": [_entry_dict(w, quiz, paraphrases) for w, quiz in queue],
        "idx": idx,
        "batch_start": 0 if review else int(state.get("batch_start", 0)),
        "review": review,
        "missed": 0 if review else bcounts.get("forgot", 0),
        "counts": bcounts,
        "review_available": review_available,
        "unseen_count": unseen_count,
        "extra_batch": recite.EXTRA_NEW_BATCH,
    })


@app.post("/api/recite/extra")
def api_recite_extra():
    body = request.get_json(silent=True) or {}
    client_date = str(body.get("date", "")).strip() if isinstance(body, dict) else ""
    today = date.today().isoformat()
    if client_date and client_date != today:
        return jsonify({"error": "session expired"}), 409

    with data_lock():
        state = recite.load_json(STATE_PATH)
        if state.get("date") != today:
            return jsonify({"error": "session expired"}), 409
        sections = recite.load_sections(WORDS_PATH)
        srs = recite.load_json(SRS_PATH)
        paraphrases = recite.load_json(PARAPHRASES_PATH)
        queue, state, idx = recite.append_extra_new_words(
            sections, state, today, srs)
        unseen_count = recite.count_unseen_words(sections, srs, state)
        bcounts = recite.batch_counts(state)
        recite.save_json(STATE_PATH, state)
    return jsonify({
        "date": today,
        "queue": [_entry_dict(w, quiz, paraphrases) for w, quiz in queue],
        "idx": idx,
        "batch_start": int(state.get("batch_start", 0)),
        "review": False,
        "missed": bcounts.get("forgot", 0),
        "counts": bcounts,
        "review_available": False,
        "unseen_count": unseen_count,
        "extra_batch": recite.EXTRA_NEW_BATCH,
    })


@app.post("/api/recite/answer")
def api_recite_answer():
    body = _json_body()
    word = str(body.get("word", "")).strip()
    rating = body.get("rating")
    if rating is None and "known" in body:
        rating = body.get("known") is True
    today = date.today().isoformat()

    with data_lock():
        state = recite.load_json(STATE_PATH)
        if state.get("date") != today:
            return jsonify({"error": "session expired"}), 409

        sections = recite.load_sections(WORDS_PATH)
        srs = recite.load_json(SRS_PATH)
        result = recite.apply_session_answer(
            sections,
            state,
            srs,
            word=word,
            rating=rating,
            raw_idx=body.get("idx"),
            today=today,
        )
        unseen_count = recite.count_unseen_words(sections, srs, state)
        recite.save_json(SRS_PATH, srs)
        recite.save_json(STATE_PATH, state)

    return jsonify({
        "idx": result["idx"],
        "batch_start": result["batch_start"],
        "missed": result["missed"],
        "counts": result["counts"],
        "review_available": result["review_available"],
        "unseen_count": unseen_count,
        "extra_batch": recite.EXTRA_NEW_BATCH,
    })


@app.get("/api/recite/example")
def api_recite_example():
    with data_lock():
        entry = recite.find_word(recite.load_sections(WORDS_PATH),
                                 request.args.get("word", ""))
        if entry is None:
            return jsonify({"example": "", "synonyms": [], "nuance": ""})
        key = entry.word.lower()
        example = recite.load_json(EXAMPLES_PATH).get(key, "")
        para = recite.load_json(PARAPHRASES_PATH).get(key)

    need_ex = not example
    need_para = not para
    if need_ex or need_para:
        with ThreadPoolExecutor(max_workers=2) as pool:
            f_ex = (pool.submit(generate_example, entry.word, entry.translation)
                    if need_ex else None)
            f_para = (pool.submit(generate_paraphrase, entry.word, entry.translation)
                      if need_para else None)
            new_ex = f_ex.result() if f_ex else ""
            new_para = f_para.result() if f_para else {}

        if new_ex or new_para:
            with data_lock():
                if new_ex:
                    cached_ex = recite.load_json(EXAMPLES_PATH)
                    cached_ex[key] = new_ex
                    recite.save_json(EXAMPLES_PATH, cached_ex)
                    example = new_ex
                if new_para:
                    cached_p = recite.load_json(PARAPHRASES_PATH)
                    if key not in cached_p:
                        cached_p[key] = new_para
                        recite.save_json(PARAPHRASES_PATH, cached_p)
                        para = new_para

    para = para or {}
    return jsonify({
        "example": example,
        "synonyms": para.get("synonyms", []),
        "nuance": para.get("nuance", ""),
    })


@app.get("/api/tts")
def api_tts():
    text = " ".join(request.args.get("text", "").strip().split())
    if not text or len(text) > 500:
        abort(400)

    with data_lock():
        sections = recite.load_sections(WORDS_PATH)
        allowed = recite.find_word(sections, text) is not None
        if not allowed:
            examples = recite.load_json(EXAMPLES_PATH)
            norm_lower = text.lower()
            allowed = any(
                " ".join(str(v).strip().split()).lower() == norm_lower
                for v in examples.values()
            )
    if not allowed:
        abort(404)

    mp3_path = synthesize_mp3(text)
    if mp3_path is None:
        return jsonify({"error": "tts unavailable"}), 503
    return send_file(mp3_path, mimetype="audio/mpeg", max_age=86400)


# ── Words (Add / List / Edit) ─────────────────────────────────────

@app.get("/api/words")
def api_list_words():
    today = date.today().isoformat()
    with data_lock():
        sections = recite.load_sections(WORDS_PATH)
        srs = recite.load_json(SRS_PATH)
        paraphrases = recite.load_json(PARAPHRASES_PATH)

    items = []
    learned_count = 0
    due_count = 0
    for s in sections:
        for w in s.words:
            key = w.word.lower()
            rec = srs.get(key) or {}
            para = paraphrases.get(key) or {}
            if rec:
                learned_count += 1
                if rec.get("due", "") <= today:
                    due_count += 1
            items.append({
                "word": w.word,
                "translation": w.translation,
                "section": w.section,
                "interval": rec.get("interval", 0),
                "due": rec.get("due", ""),
                "synonyms": para.get("synonyms", []),
                "nuance": para.get("nuance", ""),
            })
    return jsonify({
        "stats": {
            "total": len(items),
            "sections": len(sections),
            "learned": learned_count,
            "due": due_count,
        },
        "words": items,
    })


@app.post("/api/words")
def api_add_word():
    body = _json_body()
    word = str(body.get("word", "")).strip()
    translation = str(body.get("translation", "")).strip()
    synonyms = _parse_synonyms(body.get("synonyms", ""))
    nuance = str(body.get("nuance", "")).strip()[:80]
    if not word or not translation:
        return jsonify({"ok": False, "error": "请填写英文和释义"}), 400
    if (not recite.is_valid_cell(word, 100) or word.startswith("-")
            or not recite.is_valid_cell(translation, 500)):
        return jsonify({"ok": False,
                        "error": "不能包含 | 或换行，英文不能以 - 开头"}), 400

    today = date.today().isoformat()
    with data_lock():
        existing = recite.find_word(recite.load_sections(WORDS_PATH), word)
        if existing is not None:
            state = recite.load_json(STATE_PATH)
            srs = recite.load_json(SRS_PATH)
            recite.requeue_duplicate_word(state, srs, existing, today)
            recite.save_json(SRS_PATH, srs)
            if state.get("date") == today:
                recite.save_json(STATE_PATH, state)
            if synonyms or nuance:
                paraphrases = recite.load_json(PARAPHRASES_PATH)
                cur = paraphrases.get(existing.word.lower()) or {}
                merged_syns = _parse_synonyms(
                    list(cur.get("synonyms", [])) + synonyms)
                paraphrases[existing.word.lower()] = {
                    "synonyms": merged_syns,
                    "nuance": nuance or cur.get("nuance", ""),
                }
                recite.save_json(PARAPHRASES_PATH, paraphrases)
            return jsonify({
                "ok": True, "duplicate": True,
                "word": existing.word, "translation": existing.translation,
            })

        num = recite.append_word(WORDS_PATH, word, translation)
        if synonyms or nuance:
            paraphrases = recite.load_json(PARAPHRASES_PATH)
            paraphrases[word.lower()] = {"synonyms": synonyms, "nuance": nuance}
            recite.save_json(PARAPHRASES_PATH, paraphrases)
    return jsonify({"ok": True, "duplicate": False, "section": num})


@app.put("/api/words")
def api_edit_word():
    body = _json_body()
    old_word = str(body.get("old_word", "")).strip()
    word = str(body.get("word", "")).strip()
    translation = str(body.get("translation", "")).strip()
    has_para = "synonyms" in body or "nuance" in body
    synonyms = _parse_synonyms(body.get("synonyms", "")) if "synonyms" in body else None
    nuance = str(body.get("nuance", "")).strip()[:80] if "nuance" in body else None
    if not old_word or not word or not translation:
        return jsonify({"ok": False, "error": "请填写完整的英文和释义"}), 400
    if (not recite.is_valid_cell(word, 100) or word.startswith("-")
            or not recite.is_valid_cell(translation, 500)):
        return jsonify({"ok": False,
                        "error": "不能包含 | 或换行，英文不能以 - 开头"}), 400

    with data_lock():
        sections = recite.load_sections(WORDS_PATH)
        entry = recite.find_word(sections, old_word)
        if entry is None:
            return jsonify({"ok": False, "error": "未找到原单词"}), 404
        if word.lower() != old_word.lower() and recite.find_word(sections, word):
            return jsonify({"ok": False, "error": "修改后的英文单词已存在"}), 400

        state = recite.load_json(STATE_PATH)
        srs = recite.load_json(SRS_PATH)
        examples = recite.load_json(EXAMPLES_PATH)
        paraphrases = recite.load_json(PARAPHRASES_PATH)
        renamed = word.lower() != old_word.lower()
        if not recite.update_word_entry(
            WORDS_PATH, entry, word=word, translation=translation,
            state=state, srs=srs, examples=examples, paraphrases=paraphrases,
        ):
            return jsonify({"ok": False, "error": "写入词库失败，请刷新重试"}), 409
        if has_para:
            cur = paraphrases.get(word.lower()) or {}
            next_syns = cur.get("synonyms", []) if synonyms is None else synonyms
            next_nuance = cur.get("nuance", "") if nuance is None else nuance
            if next_syns or next_nuance:
                paraphrases[word.lower()] = {
                    "synonyms": next_syns, "nuance": next_nuance,
                }
            else:
                paraphrases.pop(word.lower(), None)
        if renamed:
            recite.save_json(STATE_PATH, state)
            recite.save_json(SRS_PATH, srs)
            recite.save_json(EXAMPLES_PATH, examples)
        if renamed or has_para:
            recite.save_json(PARAPHRASES_PATH, paraphrases)

    cur_para = paraphrases.get(word.lower()) or {}
    return jsonify({
        "ok": True,
        "word": word,
        "translation": translation,
        "synonyms": cur_para.get("synonyms", []),
        "nuance": cur_para.get("nuance", ""),
    })


# ── Frontend ──────────────────────────────────────────────────────

@app.get("/")
def index():
    return app.send_static_file("index.html")


def main():
    if not _load_api_key():
        print("! 未找到 API key（API.txt / API_KEY）—— AI 例句与同义替换不可用")
    if not os.environ.get("LE_NO_BROWSER"):
        webbrowser.open(f"http://{HOST}:{PORT}")
    app.run(host=HOST, port=PORT, threaded=True)


if __name__ == "__main__":
    main()
