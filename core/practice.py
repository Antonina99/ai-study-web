"""面向复核导读的本地实战题，按课程、章节和证据原句约束投放范围。"""
import json
from functools import lru_cache
from pathlib import Path

from core import evidence

BANK = Path(__file__).resolve().parents[1] / "assets" / "practice.json"


@lru_cache(maxsize=1)
def _bank() -> dict:
    """缺失或损坏时继续走普通导读补题。"""
    try:
        content = json.loads(BANK.read_text(encoding="utf8"))
    except (ValueError, OSError):
        return {}
    return content if isinstance(content, dict) else {}


def _checked(row: dict, entry: dict) -> dict | None:
    """仅从当前导读取回实际原句和出处，独立复制选项以免污染后续测评。"""
    if not isinstance(row, dict) or not all(
            isinstance(row.get(k), str) and row[k].strip() for k in ("q", "quote", "why", "pitfall")):
        return None
    options = row.get("options")
    answer = row.get("answer")
    if (not isinstance(options, list) or len(options) != 4
            or not all(isinstance(v, str) and v.strip() for v in options)
            or len({v.strip().casefold() for v in options}) != 4
            or type(answer) is not int or not 0 <= answer < 4):
        return None
    quote = row["quote"]
    if len(quote) < 8 or entry["text"].count(quote) != 1:
        return None
    return {
        "q": row["q"], "options": list(options), "answer": answer,
        "explain": row["why"] + row["pitfall"],
        "analysis": {"correct_reason": row["why"], "wrong_reasons": row["pitfall"]},
        "question_kind": "course_text", "source": "本地实战题",
        "citations": [{**entry, "quote": quote}], "citation_status": "已核对复核导读依据",
    }


def questions(course: dict, title: str, section: dict | None = None) -> list[dict]:
    """按导读范围返回未洗牌的实战题。原课程指纹失配时不再使用旧题。"""
    groups = _bank().get(title)
    if not course.get("reviewed_assets") or not isinstance(groups, dict):
        return []
    result = []
    for entry in evidence.guides(course, title, section):
        rows = groups.get(entry["id"])
        if isinstance(rows, list):
            for row in rows:
                question = _checked(row, entry)
                if question:
                    result.append(question)
    return result
