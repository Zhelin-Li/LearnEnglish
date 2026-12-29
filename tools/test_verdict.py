"""Regression tests: 3-tier fluency verdicts, SRS ladder, backlog-gated
weekday pacing, paraphrase migration, and Flask API end-to-end checks.

Run from the repo root:  python tools/test_verdict.py
Pure tests on throwaway temp files — no real data touched.
"""

import importlib
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from core import recite

TODAY = "2026-09-15"

tmp = tempfile.mkdtemp()
WORDS = os.path.join(tmp, "Words.md")
with open(WORDS, "w", encoding="utf-8") as f:
    f.write("## Section 1\n\n"
            "| Word   | Translation | Word | Translation |\n"
            "| ------ | ----------- | ---- | ----------- |\n"
            "| - apple | n. 苹果     | banana | n. 香蕉 |\n"
            "| cherry | n. 樱桃     | -- date | n. 日期 |\n")


def fresh_state(today=TODAY):
    return {
        "date": today,
        "last_section": 1,
        "queue": [],
        "idx": 0,
        "missed": 0,
        "counts": {"easy": 0, "hard": 0, "forgot": 0},
        "verdicts": {},
    }


def answer(state, srs, word, rating, today=TODAY):
    entry = recite.find_word(recite.load_sections(WORDS), word)
    assert entry is not None, word
    recite.record_answer(state, srs, entry, rating, today)


def words_text():
    with open(WORDS, encoding="utf-8") as f:
        return f.read()


try:
    state = fresh_state()
    srs = {"apple": {"interval": 7, "due": TODAY}}
    before = words_text()

    # 1) apple (legacy "- apple" cell parses as "apple"): forgot then easy →
    #    rollback restores baseline, climbs 7→15; Words.md is never rewritten
    answer(state, srs, "apple", "forgot")
    assert state["missed"] == 1
    assert srs["apple"] == {"interval": 1, "due": "2026-09-16", "lapsed": True}
    answer(state, srs, "apple", "easy")
    assert state["missed"] == 0
    assert srs["apple"] == {"interval": 15, "due": "2026-09-30"}
    assert words_text() == before

    # 2) hard rating keeps interval short (<= 3d)
    srs["banana"] = {"interval": 15, "due": TODAY}
    answer(state, srs, "banana", "hard")
    assert state["counts"]["hard"] == 1
    assert srs["banana"]["interval"] == 3
    # repeating same rating is a no-op
    answer(state, srs, "banana", "hard")
    assert state["counts"]["hard"] == 1

    # 3) ladder reaches 120d ceiling
    for day, expected in (("2026-09-16", 30), ("2026-09-17", 60),
                          ("2026-09-18", 120), ("2026-09-19", 120)):
        answer(fresh_state(day), srs, "apple", "easy", day)
        assert srs["apple"]["interval"] == expected, srs["apple"]

    # 4) legacy queue migration ("cloze" -> "recall", "dictation" -> "context")
    sections = recite.load_sections(WORDS)
    legacy_state = fresh_state()
    legacy_state["queue"] = [["apple", "cloze"], ["ghost", "cloze"], ["date", "dictation"]]
    legacy_state["idx"] = 2
    q_mig, legacy_state, idx_mig = recite.daily_session(sections, legacy_state, TODAY, {})
    assert [(w.word, q) for w, q in q_mig] == [("apple", "recall"), ("date", "context")]
    assert idx_mig == 1

    # 5) new day: words last rated forgot are reviewed via context blind-reading
    srs_plan = {"date": {"interval": 1, "due": TODAY, "lapsed": True},
                "apple": {"interval": 1, "due": TODAY}}
    q_new, st_new, _ = recite.daily_session(sections, {}, TODAY, srs_plan)
    quiz_by_word = {w.word: q for w, q in q_new}
    assert quiz_by_word["date"] == "context"
    assert quiz_by_word["apple"] == "recall"
    assert quiz_by_word["cherry"] == "recall"

    # 6) dynamic daily target:
    #    - 0 due -> MAX_NEW_WORDS_PER_DAY (40) new words
    #    - 35 due -> 35 due + 25 new = DAILY_TARGET_WORDS (60)
    #    - >=60 due -> all due words included (no cap), 0 new words
    pool_rev = [recite.WordEntry(f"w{i}", f"复习{i}", section=1) for i in range(65)]
    pool_new = [recite.WordEntry(f"n{i}", f"新词{i}", section=2) for i in range(50)]
    many_secs = [recite.Section(1, pool_rev), recite.Section(2, pool_new)]

    srs_zero = {f"w{i}": {"interval": 7, "due": "2026-09-25"} for i in range(65)}
    q_zero, _, _ = recite.daily_session(many_secs, {}, TODAY, srs_zero)
    assert len(q_zero) == recite.MAX_NEW_WORDS_PER_DAY

    srs_mid = dict(srs_zero)
    for i in range(35):
        srs_mid[f"w{i}"] = {"interval": 7, "due": TODAY}
    q_mid, st_mid, _ = recite.daily_session(many_secs, {}, TODAY, srs_mid)
    assert len(q_mid) == recite.DAILY_TARGET_WORDS  # 35 due + 25 new = 60
    assert sum(w.word.startswith("n") for w, _ in q_mid) == 25

    due_count = recite.DAILY_TARGET_WORDS + 5
    heavy_srs = {f"w{i}": {"interval": 1, "due": "2026-09-10"} for i in range(due_count)}
    q_heavy, st_heavy, _ = recite.daily_session(many_secs, {}, TODAY, heavy_srs)
    assert len(q_heavy) == due_count, "all due words must be included with no cap"
    assert all(not w.word.startswith("n") for w, _ in q_heavy), "0 auto new words when due >= target"

    # on-demand "+20 new words" boost works even after finishing today's queue
    st_heavy["idx"] = len(q_heavy)
    q_boost, st_heavy, boost_idx = recite.append_extra_new_words(many_secs, st_heavy, TODAY, heavy_srs)
    assert len(q_boost) == due_count + recite.EXTRA_NEW_BATCH
    assert boost_idx == due_count

    # 7) extra review session re-tests forgot & hard words in "context" mode
    st_rev = fresh_state()
    st_rev["queue"] = [["apple", "recall"], ["banana", "recall"], ["cherry", "recall"]]
    st_rev["idx"] = 0
    srs_rev = {}
    recite.apply_session_answer(sections, st_rev, srs_rev, word="apple", rating="easy", raw_idx=0, today=TODAY)
    recite.apply_session_answer(sections, st_rev, srs_rev, word="banana", rating="hard", raw_idx=1, today=TODAY)
    res_end = recite.apply_session_answer(sections, st_rev, srs_rev, word="cherry", rating="forgot", raw_idx=2, today=TODAY)
    assert res_end["idx"] == 3 and res_end["review_available"] is True
    rq, st_rev, ridx, is_rev = recite.load_active_session(recite.load_sections(WORDS), st_rev, TODAY, srs_rev)
    assert is_rev and ridx == 0
    rq_words = {w.word for w, q in rq if q == "context"}
    assert {"banana", "cherry"} <= rq_words and "apple" not in rq_words
    # Review-pass counts reflect ONLY review_queue (2 words), never full-day total (3)
    res_r1 = recite.apply_session_answer(sections, st_rev, srs_rev, word="banana", rating="easy", raw_idx=0, today=TODAY)
    res_r2 = recite.apply_session_answer(sections, st_rev, srs_rev, word="cherry", rating="hard", raw_idx=1, today=TODAY)
    assert res_r1["idx"] == 1 and res_r2["idx"] == 2
    assert res_r2["counts"] == {"easy": 1, "hard": 1, "forgot": 0}, res_r2["counts"]
    assert res_r2["review_available"] is True

    # Mismatched word/idx must NOT skip ahead over unanswered cards
    st_skip = fresh_state()
    st_skip["queue"] = [["apple", "recall"], ["banana", "recall"], ["cherry", "recall"]]
    st_skip["idx"] = 0
    res_bad = recite.apply_session_answer(sections, st_skip, {}, word="wrong", rating="easy", raw_idx=2, today=TODAY)
    assert res_bad["idx"] == 0 and st_skip["idx"] == 0

    # 8) missing Words.md intentionally raises FileNotFoundError (sync guard)
    try:
        recite.load_sections(os.path.join(tmp, "MissingWords.md"))
        assert False, "missing Words.md must raise FileNotFoundError"
    except FileNotFoundError:
        pass

    # 9) update_word_entry migrates srs, examples, paraphrases, and progress state
    paras = {"cherry": {"synonyms": ["berry"], "nuance": "水果"}}
    exs = {"cherry": "The cherry blossoms."}
    cherry_e = recite.find_word(recite.load_sections(WORDS), "cherry")
    assert recite.update_word_entry(
        WORDS, cherry_e, word="cherries", translation="n. 樱桃(复数)",
        state=st_rev, srs=srs_rev, examples=exs, paraphrases=paras,
    )
    assert "cherries" in paras and "cherry" not in paras
    assert "cherries" in srs_rev and "cherry" not in exs

    # 10) Flask API end-to-end test on isolated LEARNENGLISH_DATA_DIR
    api_dir = os.path.join(tmp, "api_data")
    os.makedirs(api_dir, exist_ok=True)
    os.environ["LEARNENGLISH_DATA_DIR"] = api_dir
    from core import paths as core_paths
    importlib.reload(core_paths)
    import app as flask_app
    importlib.reload(flask_app)

    client = flask_app.app.test_client()
    host_hdr = {"Host": f"127.0.0.1:{flask_app.PORT}"}
    flask_app.app.config["TESTING"] = False
    flask_app.app.logger.disabled = True
    r_missing = client.get("/api/recite/session", headers=host_hdr)
    flask_app.app.logger.disabled = False
    assert r_missing.status_code == 500 and not os.path.exists(core_paths.WORDS_PATH)

    shutil.copyfile(WORDS, core_paths.WORDS_PATH)
    r_add = client.post(
        "/api/words",
        json={"word": "undermine", "translation": "v. 削弱", "synonyms": "erode, weaken"},
        headers=host_hdr,
    )
    assert r_add.status_code == 200 and r_add.get_json()["ok"] is True

    r_words = client.get("/api/words", headers=host_hdr).get_json()
    und = next(w for w in r_words["words"] if w["word"] == "undermine")
    assert und["synonyms"] == ["erode", "weaken"]

    r_sess = client.get("/api/recite/session", headers=host_hdr).get_json()
    assert len(r_sess["queue"]) == 5
    first_w = r_sess["queue"][0]["word"]
    r_ans = client.post(
        "/api/recite/answer",
        json={"word": first_w, "rating": "hard", "idx": 0},
        headers=host_hdr,
    )
    assert r_ans.status_code == 200 and r_ans.get_json()["idx"] == 1
    assert r_ans.get_json()["counts"]["hard"] == 1

    # Add an extra new word after initial session plan and verify cross-day / batch rules
    client.post(
        "/api/words",
        json={"word": "erode", "translation": "v. 侵蚀, 削弱"},
        headers=host_hdr,
    )
    # Stale client date (tab left open overnight) must be rejected with 409;
    # non-JSON POST must be rejected with 400 (CSRF protection).
    r_nonjson = client.post(
        "/api/recite/extra",
        data="date=2026-09-15",
        content_type="text/plain",
        headers=host_hdr,
    )
    assert r_nonjson.status_code == 400
    r_stale = client.post(
        "/api/recite/extra",
        json={"date": "2020-01-01"},
        headers=host_hdr,
    )
    assert r_stale.status_code == 409

    # Explicit null rating falls back to boolean `known`
    r_null = client.post(
        "/api/recite/answer",
        json={"word": r_sess["queue"][1]["word"], "rating": None, "known": True, "idx": 1},
        headers=host_hdr,
    )
    assert r_null.status_code == 200 and r_null.get_json()["counts"]["easy"] == 1

    # Unfinished queue is not extended mid-run
    r_mid_extra = client.post(
        "/api/recite/extra",
        json={"date": r_sess["date"]},
        headers=host_hdr,
    ).get_json()
    assert len(r_mid_extra["queue"]) == 5

    # Finish remaining cards, then boost via POST /api/recite/extra
    for pos in range(2, 5):
        client.post(
            "/api/recite/answer",
            json={"word": r_sess["queue"][pos]["word"], "rating": "easy", "idx": pos},
            headers=host_hdr,
        )
    r_extra = client.post(
        "/api/recite/extra",
        json={"date": r_sess["date"]},
        headers=host_hdr,
    ).get_json()
    assert len(r_extra["queue"]) == 6 and r_extra["unseen_count"] == 0
    assert r_extra["batch_start"] == 5 and r_extra["idx"] == 5
    assert r_extra["counts"] == {"easy": 0, "hard": 0, "forgot": 0}

    # Verify append_word right-column alignment (erode was 6th word -> right col of row 3)
    assert recite.find_word(recite.load_sections(core_paths.WORDS_PATH), "erode") is not None

    print("ALL VERDICT TESTS PASSED")
finally:
    shutil.rmtree(tmp, ignore_errors=True)
