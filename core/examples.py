"""
AI example sentence & IELTS paraphrase generation (DeepSeek API).
"""

from __future__ import annotations

import json
import os
import re
import sys
import threading
import time
import httpx
from openai import OpenAI

BASE_URL = os.environ.get("API_BASE_URL", "https://api.deepseek.com")
MODEL = os.environ.get("API_MODEL", "deepseek-flash")


def _load_api_key() -> str:
    # API.txt in the repo root (per-machine, gitignored), else env var
    api_txt = os.path.join(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))), "API.txt")
    if os.path.isfile(api_txt):
        with open(api_txt, encoding="utf-8") as f:
            key = f.read().strip()
        if key:
            return key
    return os.environ.get("API_KEY", "").strip()


# ── AI client ───────────────────────────────────────────────

_client: OpenAI | None = None
_client_key: str = ""
_client_lock = threading.Lock()


def _get_client() -> OpenAI | None:
    global _client, _client_key
    api_key = _load_api_key()
    if not api_key:
        return None
    with _client_lock:
        if _client is None or api_key != _client_key:
            # Manual fast retry in ask(); keep SDK max_retries=0 so a stuck
            # request never blocks for 30s * 3 = 90s.
            _client = OpenAI(api_key=api_key, base_url=BASE_URL, max_retries=0)
            _client_key = api_key
        return _client


def ask(system: str, user: str, *, thinking: bool = False) -> str:
    """Call AI Model via SSE streaming to avoid DeepSeek non-streaming
    ReadTimeout stalls under peak load. Returns response text or ''."""
    client = _get_client()
    if client is None:
        return ""

    timeout = httpx.Timeout(
        connect=8.0,
        read=60.0 if thinking else 15.0,
        write=10.0,
        pool=10.0,
    )
    kwargs: dict = {
        "model": MODEL,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "stream": True,
        "timeout": timeout,
        "reasoning_effort": "high" if thinking else "low",
        "extra_body": {"thinking": {"type": "enabled" if thinking else "disabled"}},
    }

    attempts = 2
    last_exc: Exception | None = None
    for attempt in range(attempts):
        try:
            parts: list[str] = []
            with client.chat.completions.create(**kwargs) as stream:
                for chunk in stream:
                    if not chunk.choices:
                        continue
                    delta = chunk.choices[0].delta
                    if delta and delta.content:
                        parts.append(delta.content)
            return "".join(parts).strip()
        except Exception as exc:
            last_exc = exc
            if attempt + 1 < attempts:
                time.sleep(0.3)
    print(f"[examples] AI 请求失败: {last_exc}", file=sys.stderr)
    return ""


def _strip_quotes(text: str) -> str:
    return re.sub(r'^["“”]+|["“”]+$', "", text.strip()).strip()


def _parse_json_obj(raw: str) -> dict:
    if not raw:
        return {}
    cleaned = re.sub(r"^```(?:json)?|```$", "", raw.strip(), flags=re.MULTILINE).strip()
    try:
        data = json.loads(cleaned)
        return data if isinstance(data, dict) else {}
    except json.JSONDecodeError:
        return {}


def _clean_paraphrase(word: str, data: dict) -> dict:
    raw_syns = data.get("synonyms") or []
    syns = [
        str(s).strip() for s in raw_syns
        if isinstance(s, str) and str(s).strip()
        and str(s).strip().lower() != word.strip().lower()
    ][:4]
    nuance = str(data.get("nuance", "")).strip()[:80]
    if not syns and not nuance:
        return {}
    return {"synonyms": syns, "nuance": nuance}


# ── Example & paraphrase generation ────────────────────────────────

_EXAMPLE_RULES = (
    "1. 真实题材：根据词条属性自然选择「现代科技/软件与系统工程」或「雅思外刊（科普、经济、生态、社会观察）」的具体场景，绝不生硬混搭。\n"
    "2. 地道搭配（Collocation）：将该词放在母语者最高频、最值得背诵的固定搭配或典型句型中使用；若词条含 ...、sb.、sth. 等占位符，必须替换为具体自然的英文成分。\n"
    "3. 语境自解释（Context Clues）：写出具体的因果、对比或技术/生活细节，使读者仅凭上下文逻辑就能推导出该词含义；严禁使用 the committee、rigorous scrutiny、ambitious reforms、stakeholders 等空洞套话敷衍。\n"
    "4. 自然流畅、拒绝炫技：用清晰紧凑的主干与自然逻辑连接表达高水平英语；除非词条本身语法要求（如 scarcely），严禁套用 Only when / Only after / Only if / Not until / Had ... not / Were ... to / Should ... fail to 等生硬倒装或虚拟语气模板。除目标词外，其余词汇保持清晰自然，不要堆砌生僻词。\n"
    "5. 词形与长度：优先原样包含词条核心部分（仅在语法自然度必需时允许最基础的时态、单复数或 be 动词变形）；全句 14–24 词，言之有物，绝不塞无意义插入语凑字数。\n"
)


def generate_example(word: str, translation: str = "") -> str:
    """Generate a natural, high-value example sentence (IELTS / tech prose)."""
    user_prompt = f"词条：{word}\n中文释义：{translation}" if translation else f"词条：{word}"
    raw = ask(
        (
            "你是一位母语级英语科技与社科期刊编辑（《The Economist》《New Scientist》《MIT Technology Review》风格）。\n"
            "请为给定英文词条写 1 个地道、通顺、高信息密度的英文例句，服务于「看语境猜词义」与「记忆核心搭配」。\n"
            "要求：\n"
            f"{_EXAMPLE_RULES}"
            "只输出英文例句本身，不要编号、不要引号、不要中文或任何解释。"
        ),
        user_prompt,
    )
    return _strip_quotes(raw)


def generate_paraphrase(word: str, translation: str = "") -> dict:
    """Generate IELTS Reading paraphrase synonyms and a concise nuance note."""
    zh = f"({translation})" if translation else ""
    raw = ask(
        (
            "你是雅思阅读高分教研老师。针对给定英文单词/短语，提炼它在雅思阅读中最常见的同义替换与考点提示。\n"
            "严格输出 JSON 对象（不要输出其他内容）：\n"
            "{\"synonyms\": [\"同义替换1\", \"同义替换2\", \"同义替换3\"], \"nuance\": \"一句话中文提示\"}\n"
            "要求：\n"
            "1. synonyms 给 2-4 个雅思真题高频英文同义词或短语（不要包含原词本身）；\n"
            "2. nuance 控制在 28 字以内，点明逻辑极性（正向/负向/中性）或熟词僻义/易混词提醒。"
        ),
        f"{word} {zh}",
        thinking=False,
    )
    return _clean_paraphrase(word, _parse_json_obj(raw))


def generate_card_bundle(word: str, translation: str = "") -> tuple[str, dict]:
    """Generate both the example sentence and IELTS paraphrase in ONE API call."""
    user_prompt = f"词条：{word}\n中文释义：{translation}" if translation else f"词条：{word}"
    raw = ask(
        (
            "你是一位母语级英语期刊编辑兼雅思阅读教研老师（《The Economist》《New Scientist》《MIT Technology Review》风格）。\n"
            "请一次为给定英文词条生成 1 个高质量英文例句、雅思高频同义替换与考点提示。\n"
            "严格输出 JSON 对象（不要输出其他内容）：\n"
            "{\"example\": \"英文例句\", \"synonyms\": [\"同义替换1\", \"同义替换2\", \"同义替换3\"], \"nuance\": \"一句话中文提示\"}\n"
            "例句要求：\n"
            f"{_EXAMPLE_RULES}"
            "同义替换与提示要求：\n"
            "6. synonyms 给 2-4 个雅思真题高频英文同义词或短语（不要包含原词本身）；\n"
            "7. nuance 控制在 28 字以内，点明逻辑极性（正向/负向/中性）或熟词僻义/易混词提醒。"
        ),
        user_prompt,
        thinking=False,
    )
    data = _parse_json_obj(raw)
    example = _strip_quotes(str(data.get("example", ""))) if data else ""
    para = _clean_paraphrase(word, data)
    return example, para
