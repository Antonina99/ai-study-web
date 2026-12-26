"""自动出题专测。只生成待审输入、离线回放，不读取密钥、不主动请求模型。"""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
from unittest.mock import patch

from core import data, kb, llm, materials, portable, quiz_sources, retrieval
from tests.quality_benchmark import quiz_checks

PAIRED = [
    ("1-1", 12, "llm_algorithm"), ("1-2", 4, "agent_fullstack"),
    ("2-7", 8, "ai_pm_architect"), ("3-1", 14, "agent_fullstack"),
    ("3-5", 8, "agent_fullstack"), ("3-8", 14, "llm_algorithm"),
    ("4-3", 8, "llm_algorithm"), ("4-8", 14, "infra_devops"),
]
HOLDOUT = [
    ("1-3", 14, "prompt_coding"), ("3-0", 4, "agent_fullstack"),
    ("3-4", 10, "ai_pm_architect"), ("3-7", 8, "llm_algorithm"),
]
BATCHES = {"baseline": PAIRED, "optimized": PAIRED, "holdout": HOLDOUT}
BASE = Path(__file__).resolve().parents[1] / ".course_review" / "quality" / "quiz_v2"
RATINGS = Path(__file__).with_name("quiz_ratings.json")
AXES = ("accuracy", "relevance", "uniqueness", "citation_support")
COUNT = 3


def samples(cases):
    """使用现网公开摘要及轻量索引，通过页面入口截取真实请求。"""
    items = {i["id"]: i for i in data.COURSE_INDEX}
    with patch.object(materials, "FILES", BASE / "absent"), \
            patch.object(retrieval, "MODELS", portable.PortableModels()), \
            patch.object(data.st, "session_state", {"chat_msgs": [], "cleaned_cache": {}}):
        if materials.catalog():
            raise ValueError("评测目录不能包含本机配套文件")
        for n, (key, number, career) in enumerate(cases, 1):
            item = items[key]
            course = data.KB["courses"][item["kb_name"]]
            section = data.course_sections(course)[number - 1]
            ctx = kb.kb_course_context(course, max_chars=4000, section=section)
            with patch.object(llm, "call_llm", return_value="[]") as capture, \
                    patch.object(data, "generate_practical_quiz", wraps=data.generate_practical_quiz) as gen:
                data.generate_practical_quiz_api(ctx, career, COUNT, item, section, "mock", "qwen-plus")
            capture.assert_called_once()
            user, system = capture.call_args.args[:2]
            entries = gen.call_args.kwargs["evidence"]
            if any(e["id"].split("-")[0] in ("code", "note", "pdf") and
                   not e.get("summary_only") for e in entries):
                raise ValueError("发现未公开的配套资料")
            yield dict(name=f"{n:02d}", course=key, section=number, career=career, title=section["title"],
                       system=system, user=user, evidence=entries, generation=capture.call_args.kwargs)


def prepare(batch: str) -> None:
    """生成一个新批次，已有答卷不能被覆盖。"""
    folder = BASE / batch
    folder.mkdir(parents=True, exist_ok=False)
    for sample in samples(BATCHES[batch]):
        path = folder / (sample["name"] + ".input.json")
        path.write_text(json.dumps(sample, ensure_ascii=False), "utf8")
        print(sample["name"], sample["title"], len(sample["user"]),
              [e["id"] for e in sample["evidence"]], flush=True)


def read_samples(batch: str) -> tuple[dict, str]:
    """按请求顺序关联章节与答卷。用未经换行转换的原始字节计算指纹。"""
    folder = BASE / batch
    digest = hashlib.sha256()
    records = {}
    for n, case in enumerate(BATCHES[batch], 1):
        name = f"{n:02d}"
        raw = (folder / f"{name}.input.json").read_bytes()
        path = folder / f"{name}.response.txt"
        reply = path.read_bytes() if path.exists() else b""
        sample = json.loads(raw)
        if sample["name"] != name or (sample["course"], sample["section"], sample["career"]) != case:
            raise ValueError(f"{name} 与评测章节清单不符")
        digest.update(raw)
        digest.update(reply)
        records[name] = sample, reply.decode("utf8").strip()
    return records, digest.hexdigest()


def replay(sample: dict, reply: str) -> tuple[dict, int]:
    """按原始下标逐题验收，统计本节在 AI 题之外能补充的本地题数。"""
    kept = []
    title = next(i["kb_name"] for i in data.COURSE_INDEX if i["id"] == sample["course"])
    section = data.course_sections(data.KB["courses"][title])[sample["section"] - 1]
    if section["title"] != sample["title"]:
        raise ValueError(f"{sample['name']} 当前章节已变动，不能沿用旧章节补题")
    scoped = quiz_sources.select(sample["evidence"], section)
    allowed = {e["id"] for e in scoped}
    rows = quiz_checks(reply, scoped, kept, COUNT)
    issues = {f"{sample['name']}-{n}": row["issue"] for n, row in enumerate(rows, 1)}
    removed = {e["id"] for e in sample["evidence"]} - allowed
    for n, row in enumerate(rows, 1):
        if removed.intersection(row.get("unknown_ids", [])):
            issues[f"{sample['name']}-{n}"] = "来源未通过当前章节筛选"
    supplemented = data.supplement_questions(kept, title, section, COUNT)
    return issues, len(supplemented) - len(kept)


def summarize(keys: list[str], ratings: dict, groups: dict, supplements: int = 0) -> dict:
    """按节统计缺题，不用其他章节的超额返回或本地补题抵扣原始缺题。"""
    counts = Counter(key.split("-")[0] for key in keys)
    missing = sum(max(0, COUNT - counts[name]) for name in groups)
    if not 0 <= supplements <= missing:
        raise ValueError("补题数量超出缺题数量")
    scores = []
    for key in keys:
        if key in ratings:
            bits, reason = ratings[key]
            if not isinstance(bits, str) or len(bits) != 4 or set(bits) - {"0", "1"} or not reason:
                raise ValueError(f"{key} 的四项评分或理由无效")
            scores.append(bits)
    return dict(count=len(keys), missing=missing, supplements=supplements, unfilled=missing - supplements,
                reviewed=len(scores), all_pass=scores.count("1111") if scores else None,
                **{axis: sum(s[i] == "1" for s in scores) if scores else None for i, axis in enumerate(AXES)})


def score(batch: str) -> dict:
    """仅匹配原批次时载入四项审阅分与当时录取结果，独立计算当前版本的回放结果。"""
    records, digest = read_samples(batch)
    saved = json.loads(RATINGS.read_text("utf8")).get(batch, {}) if RATINGS.exists() else {}
    if saved.get("sha256") != digest:
        saved = {}
    ratings = saved.get("ratings", {})
    issues, supplements = {}, 0
    for sample, reply in records.values():
        rows, extra = replay(sample, reply)
        issues.update(rows)
        supplements += extra
    accepted = [key for key, issue in issues.items() if not issue]
    historical = None
    if saved:
        old = saved["accepted"]
        if len(old) != len(set(old)) or (set(old) | set(ratings)) - issues.keys():
            raise ValueError("历史录取或评分编号与答卷不符")
        historical = dict(accepted=old, **summarize(old, ratings, records, saved["supplements"]))
    report = dict(sha256=digest, requested=COUNT * len(records),
                  missing_responses=[name for name, (_, reply) in records.items() if not reply],
                  raw=summarize(list(issues), ratings, records), historical=historical,
                  replay=dict(accepted=accepted, **summarize(accepted, ratings, records, supplements)),
                  issues={key: reason for key, reason in issues.items() if reason})
    (BASE / batch / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), "utf8")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("batch", choices=BATCHES)
    parser.add_argument("--score", action="store_true", help="回放本地答卷并统计四项审阅分")
    args = parser.parse_args()
    if args.score:
        print(json.dumps(score(args.batch), ensure_ascii=False, indent=2))
    else:
        prepare(args.batch)
