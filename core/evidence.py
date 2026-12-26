"""课程导读、课件、课堂笔记和脚本的本地分块与检索。"""
from functools import lru_cache
import hashlib
import json
import re
import unicodedata

from core import cloud_materials, kb, materials


def restrict_sources(entries, query: str):
    """只有明确指定的来源才硬过滤；一般概念提问仍跨来源检索。"""
    text = unicodedata.normalize("NFKC", query).casefold()
    prefix = re.split(r"[,。?!\n]|(?<=[中里])的", text, 1)[0]
    named = re.search(r"(?:根据|请看|查看|只看|参照|依据|仅用|仅限|只用|来自)", prefix)
    if re.search(r"\.py(?![a-z0-9_])", prefix) and named:
        return [e for e in entries if e["id"].startswith("code-")
                and re.search(r"(?<![a-z0-9_.-])" + re.escape(re.split(r"[/\\]", e["section"])[-1].casefold())
                              + r"(?![a-z0-9_.-])", prefix)]
    lesson = re.search(r"第\s*(\d+)\s*讲", prefix)
    if not named and not lesson and not re.search(r"(?:原文|课堂笔记|导读|课件)(?:里|中)", prefix):
        return entries
    types = {"original": "原文|逐字稿|转写", "guide": "导读", "pdf": "课件|pdf|幻灯片",
             "code": "源码|代码|脚本", "note": "笔记"}
    kinds = {k for k, pattern in types.items() if re.search(pattern, prefix)}
    if not kinds:
        return entries
    return [e for e in entries if e["id"].split("-")[0] in kinds
            and (not lesson or e["id"].split("-")[0] in {"original", "guide"}
                 or e["id"].split("-")[1] == lesson[1])]


def supports_quote(entry: dict, quote: str) -> bool:
    """保留符号和否定词，允许课件换行和全半角差异。"""
    def normalized(text):
        return re.sub(r"\s+", "", unicodedata.normalize("NFKC", text))
    needle = normalized(quote)
    return len(needle) >= 6 and needle in normalized(entry["text"])


def guides(course, title, section=None):
    summary = course.get("summary") or {}
    label = "复核导读" if course.get("reviewed_assets") else "课程导读"
    target = kb._summary_section_index(course, section) if section else None
    for i, part in enumerate(summary.get("sections", []), 1):
        if section and target != i - 1:
            continue
        if part.get("body"):
            yield dict(id=f"guide-{i}", course=title, section=label,
                       marker=f"第{i}节 {part.get('title', '')} {part.get('ts', '')}",
                       text=part["body"])
    if not section:
        for i, (name, text) in enumerate([
            ("摘要", summary.get("summary")), ("关键词", "、".join(summary.get("keywords") or []))
        ], 1):
            if text:
                yield dict(id=f"guide-0-{i}", course=title, section=label, marker=name, text=text)


def _safe(text):
    text = materials.redact(text)
    return re.sub(r"(?<!\w)[a-zA-Z0-9_+/=-]{32,}(?!\w)", "[长标识已省略]", text)


@lru_cache(maxsize=192)
def _chunks(path, stamp, page_stamp):
    # 文件签名参与缓存键。PDF 更新后，只有重新提取并核对摘要才可引用。
    if path.suffix == ".pdf":
        record = json.loads(path.with_suffix(".pages.json").read_text("utf8"))
        if hashlib.sha256(path.read_bytes()).hexdigest() != record["sha256"]:
            return ()
        return tuple((i, f"第{i}页", _safe(text)) for i, text in enumerate(record["pages"], 1)
                     if text.strip())
    lines = path.read_text("utf8").splitlines()
    size = 22 if path.suffix == ".py" else 8
    return tuple((start + 1, f"第{start+1}–{min(start+size, len(lines))}行",
                  _safe("\n".join(lines[start:start+size])))
                 for start in range(0, len(lines), size - 2))


def _files(title):
    note = materials.local_note(title)
    if note:
        import zipfile
        try:
            for i, paragraph in enumerate(kb.parse_docx(note), 1):
                yield dict(id=f"note-0-{i}", course=title, section=note.name,
                           marker=f"第{i}个非空段落", text=_safe(paragraph))
        except (OSError, ValueError, KeyError, zipfile.BadZipFile):
            pass
    catalog = materials.catalog()
    if not catalog:
        yield from cloud_materials.entries(title)
        return
    for number in materials.LINKS.get(title, {}).get("lessons", []):
        lesson = catalog.get(number)
        if not lesson:
            continue
        for i, (name, source) in enumerate(lesson["files"].items(), 1):
            path = materials.FILES / number / name
            kind = {".py": "code", ".pdf": "pdf", ".txt": "note"}.get(path.suffix)
            if not kind:
                continue
            try:
                stamp = path.stat().st_mtime_ns
                pages = path.with_suffix(".pages.json").stat().st_mtime_ns if kind == "pdf" else None
                chunks = _chunks(path, stamp, pages)
            except (OSError, ValueError, TypeError, KeyError):
                continue
            for offset, marker, text in chunks:
                yield dict(id=f"{kind}-{number.replace('AI大赛', 'c')}-{i}-{offset}",
                           course=lesson["title"], section=source, marker=marker, text=text)


def excerpt(entry, terms, size):
    text = entry["text"]
    if len(text) <= size:
        return entry
    lower = text.casefold()
    pos = next((lower.index(term) for term in sorted(terms, key=len, reverse=True)
                if term in lower), 0)
    start = max(0, min(len(text) - size, pos - size // 3))
    return {**entry, "text": ("…" if start else "") + text[start:start+size] +
            ("…" if start + size < len(text) else "")}


def originals(course, title, section=None):
    """先按原始段落位置限制章节，保留整课 ID 和原始时间戳。"""
    indexes = None
    if section:
        allowed = {id(segment) for segment in kb.section_original_segments(course, section)}
        segments = (course.get("original") or {}).get("segments", [])
        indexes = {i for i, segment in enumerate(segments, 1) if id(segment) in allowed}
    for entry in kb.course_original_entries(course):
        if indexes is None or entry["index"] in indexes:
            yield {**entry, "course": title, "section": (section or {}).get("title") or "整门课程"}


def candidates(course, title, section=None, anchors=()):
    """限制召回范围。配套资料需关联当前课程，章节查询还需命中章节主题。"""
    yield from originals(course, title, section)
    for guide in guides(course, title, section):
        # 关键词列表只用于构造整课查询，不能单独论证选择题答案。
        if guide["id"] != "guide-0-2":
            yield guide
    for entry in _files(title):
        text = entry["text"].casefold()
        if (entry["id"].startswith("pdf-") and entry["marker"] == "第1页"
                and len(text.strip()) < 50 and len(text.strip().splitlines()) < 4):
            continue
        if len(text.strip()) >= 5 and (not section or any(t in text for t in anchors)):
            yield entry


def passage(entry):
    """标题仅用于排名，展示的证据文本不改写。"""
    source = entry["id"].split("-")[0]
    prefix = {"guide": entry["marker"], "code": f"{entry['course']} / {entry['section']}"}.get(source)
    if source == "note" and re.search(r"(?:=>|->|→)\s*\.[a-zA-Z]{2,}", entry["text"]):
        prefix = "输出文件格式"
    return f"{prefix}\n{entry['text']}" if prefix else entry["text"]
