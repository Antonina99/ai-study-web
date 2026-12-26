"""云端配套资料的精选摘要，沿用原文件的片段编号，不提供原件或下载链接。"""

from collections import defaultdict
from collections.abc import Iterator
from functools import lru_cache
import json
import re

from core import materials


INDEX = materials.ASSETS / "cloud_materials.json"
LABELS = {"pdf": "课件摘要", "note": "笔记摘要", "code": "代码解读"}


@lru_cache(maxsize=1)
def _by_lesson() -> dict[str, list[dict]]:
    """按讲次索引经复核的摘要。文件缺失时仍可使用课程原文与导读。"""
    try:
        rows = json.loads(INDEX.read_text("utf8"))
    except (OSError, ValueError):
        return {}
    grouped = defaultdict(list)
    if not isinstance(rows, dict):
        return {}
    for source_id, row in rows.items():
        match = re.fullmatch(r"(pdf|code|note)-(c?\d+)-\d+-(\d+)", source_id)
        if not match or not isinstance(row, list) or len(row) != 3:
            continue
        if not all(isinstance(value, str) and value.strip() for value in row):
            continue
        kind, number, offset = match.groups()
        number = number.replace("c", "AI大赛")
        filename, marker, text = row
        if not marker.startswith(f"第{offset}") or materials.redact(text) != text:
            continue
        lesson = f"第 {number} 讲" if number.isdecimal() else number
        grouped[number].append({
            "id": source_id,
            "course": f"第19期 · {lesson}",
            "section": filename,
            "marker": f"{marker} · {LABELS[kind]}",
            "text": text,
            "summary_only": True,
        })
    return dict(grouped)


def entries(title: str) -> Iterator[dict]:
    """只返回与本课程关联的配套资料摘要，避免调用者改写缓存中的证据。"""
    grouped = _by_lesson()
    for number in materials.LINKS.get(title, {}).get("lessons", []):
        for row in grouped.get(number, []):
            yield dict(row)


def lessons() -> dict[str, list[dict]]:
    """供课程页按原课号展示公开摘要，不构造原件下载链接。"""
    return {n: list(map(dict, rows)) for n, rows in _by_lesson().items()}
