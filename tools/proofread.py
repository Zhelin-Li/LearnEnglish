"""
Proofread Data/Words.md with AI: catch English spelling mistakes and
wrong part-of-speech tags in the translations.

Usage:
    python tools/proofread.py            # report only
    python tools/proofread.py --apply   # fix Words.md in place (safe while app.py runs)
"""

from __future__ import annotations

import json
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from core import recite
from core.examples import ask
from core.paths import (
    EXAMPLES_PATH,
    PARAPHRASES_PATH,
    SRS_PATH,
    STATE_PATH,
    WORDS_PATH,
    data_lock,
)

BATCH = 60

SYSTEM = (
    "你是英语校对员。给你一批「英文单词/短语 | 中文释义」条目，逐条检查：\n"
    "1. 英文拼写是否正确（包括词组写法，如 pseudo code、bottom-up 都算正常，不要改）；\n"
    "2. 释义开头的词性标注（n./v./adj./adv. 等）是否与该单词的实际词性相符。\n"
    "只报告确实需要修改的条目，不要修改中文释义内容本身，只纠正词性标签。"
    "不要改大小写风格，不要「改进」没问题的条目。\n"
    "输出 JSON 数组（不要输出其他内容），每项："
    "{\"i\": 条目序号, \"word\": 修正后的英文, \"translation\": 修正后的释义, \"reason\": 简述}。"
    "没有需要修改的就输出 []。"
)


def check_batch(items: list[tuple[int, recite.WordEntry]]) -> list[dict]:
    """Ask AI to proofread one batch. Returns raw correction dicts."""
    listing = "\n".join(f"{i}. {w.word} | {w.translation}" for i, w in items)
    text = ask(SYSTEM, listing, thinking=True)
    text = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.MULTILINE).strip()
    try:
        data = json.loads(text)
        return data if isinstance(data, list) else []
    except json.JSONDecodeError:
        print(f"  ! 无法解析模型返回，跳过本批：{text[:120]}", file=sys.stderr)
        return []


def collect_corrections(words: list[recite.WordEntry]) -> list[dict]:
    """Proofread all words in batches; returns verified corrections."""
    fixes = []
    for off in range(0, len(words), BATCH):
        batch = list(enumerate(words[off:off + BATCH]))
        print(f"校对 {off + 1}–{off + len(batch)} / {len(words)} …")
        for c in check_batch(batch):
            try:
                w = batch[int(c["i"])][1]
            except (KeyError, IndexError, ValueError, TypeError):
                continue
            word = str(c.get("word", "")).strip() or w.word
            trans = str(c.get("translation", "")).strip() or w.translation
            if word.lower() == w.word.lower() and trans == w.translation:
                continue  # model flagged it but changed nothing
            if (not recite.is_valid_cell(word, 100) or word.startswith("-")
                    or not recite.is_valid_cell(trans, 500)):
                continue  # would break the table row
            if word.lower() != w.word.lower() and any(
                    x.word.lower() == word.lower() for x in words):
                continue  # would duplicate another entry
            fixes.append({"entry": w, "word": word, "translation": trans,
                          "reason": str(c.get("reason", ""))})
    return fixes


def main() -> None:
    do_apply = "--apply" in sys.argv
    with data_lock():
        words = [w for s in recite.load_sections(WORDS_PATH) for w in s.words]
    fixes = collect_corrections(words)

    if not fixes:
        print("\n✓ 没有发现问题")
        return

    print(f"\n发现 {len(fixes)} 处问题：")
    for fx in fixes:
        e = fx["entry"]
        print(f"  Section {e.section} 行{e.line_no + 1}:")
        print(f"    {e.word} | {e.translation}")
        print(f" →  {fx['word']} | {fx['translation']}   ({fx['reason']})")

    if do_apply:
        with data_lock():
            state = recite.load_json(STATE_PATH)
            srs = recite.load_json(SRS_PATH)
            examples = recite.load_json(EXAMPLES_PATH)
            paraphrases = recite.load_json(PARAPHRASES_PATH)
            applied = 0
            renamed_any = False
            for fx in fixes:
                old_word = fx["entry"].word
                sections = recite.load_sections(WORDS_PATH)
                fresh = recite.find_word(sections, old_word)
                if fresh is None:
                    continue
                is_rename = fx["word"].lower() != old_word.lower()
                if is_rename and recite.find_word(sections, fx["word"]):
                    continue
                if not recite.update_word_entry(
                    WORDS_PATH, fresh, word=fx["word"],
                    translation=fx["translation"],
                    state=state, srs=srs, examples=examples,
                    paraphrases=paraphrases,
                ):
                    continue
                applied += 1
                renamed_any = renamed_any or is_rename
            if renamed_any:
                recite.save_json(STATE_PATH, state)
                recite.save_json(SRS_PATH, srs)
                recite.save_json(EXAMPLES_PATH, examples)
                recite.save_json(PARAPHRASES_PATH, paraphrases)
        print(f"\n已修正 {applied}/{len(fixes)} 处")
    else:
        print("\n（加 --apply 可将修正写回 Words.md）")


if __name__ == "__main__":
    main()
