"""用真实课程构建限量评测输入、回放模型答卷。默认不联网，不包含密钥。"""
import argparse
import hashlib
import json
from pathlib import Path
import re
from unittest.mock import patch

from core import data, evidence, kb, llm, quality

CASES = json.loads(Path(__file__).with_name("quality_cases.json").read_text("utf8"))
QUIZZES = [("1-2", 12, "agent_fullstack"), ("3-1", 3, "agent_fullstack"),
           ("4-8", 14, "infra_devops"), ("2-7", 10, "agent_fullstack")]
BASE = Path(__file__).resolve().parents[1] / ".course_review" / "quality"
RATINGS = Path(__file__).with_name("quality_ratings.json")
AXES = ("accuracy", "relevance", "citation_support")
PER_SECTION = 2


def samples():
    """调用项目真实问答和出题入口，不把评分参考答案传给模型。"""
    items = {i["id"]: i for i in data.COURSE_INDEX}
    with patch.object(data.st, "session_state", {"chat_msgs": [], "cleaned_cache": {}}):
        for i, case in enumerate(CASES, 1):
            item = items[case["course_id"]]
            system, user, entries = data.build_qa_request(item, case["query"])
            yield dict(name=f"a{i}", query=case["query"], course=item["kb_name"],
                       system=system, user=user, evidence=entries)
        for i, (key, number, career) in enumerate(QUIZZES, 1):
            item = items[key]
            course = data.KB["courses"][item["kb_name"]]
            section = data.course_sections(course)[number - 1]
            ctx = kb.kb_course_context(course, max_chars=4000, section=section)
            with patch.object(llm, "call_llm", return_value="[]") as capture, \
                    patch.object(data, "generate_practical_quiz", wraps=data.generate_practical_quiz) as gen:
                data.generate_practical_quiz_api(ctx, career, PER_SECTION, item, section, "mock", "qwen-plus")
            if capture.call_args is None:
                raise ValueError(f"{key} 第 {number} 节没有可出题的课程资料，请检查本地索引。")
            user, system = capture.call_args.args[:2]
            yield dict(name=f"q{i}", query=section["title"], course=item["kb_name"],
                       system=system, user=user, evidence=gen.call_args.kwargs["evidence"])


def prepare(folder):
    """仅在 Git 忽略目录生成输入，防止误覆盖已有答卷。"""
    folder.mkdir(parents=True, exist_ok=False)
    for sample in samples():
        path = folder / (sample["name"] + ".input.json")
        path.write_text(json.dumps(sample, ensure_ascii=False), "utf8")
        print(sample["name"], len(sample["user"]), [x["id"] for x in sample["evidence"]], flush=True)


def read_samples(folder):
    """必须有完整的输入清单。答卷可以缺失，缺失数量仍计入报告。"""
    digest = hashlib.sha256()
    records = {}
    for prefix, size in (("a", len(CASES)), ("q", len(QUIZZES))):
        for i in range(1, size + 1):
            name = f"{prefix}{i}"
            raw = (folder / f"{name}.input.json").read_bytes()
            path = folder / f"{name}.response.txt"
            reply = path.read_bytes() if path.exists() else b""
            digest.update(raw)
            digest.update(reply)
            sample = json.loads(raw)
            if sample["name"] != name or (prefix == "a" and sample["query"] != CASES[i-1]["query"]):
                raise ValueError(f"{name} 与评测清单不一致")
            records[name] = sample, reply.decode("utf8").strip()
    return records, digest.hexdigest()


def answer_checks(case, answer, entries):
    """考点字面覆盖、目标片段和编号有效性是诊断项，各自不能判定语义正确。"""
    candidates = {entry["id"] for entry in entries}
    raw_ids = set(data._CITE.findall(answer))
    displayed = data.finalize_answer(answer, entries)
    shown_ids = [e["id"] for e in data.answer_citations(displayed, entries)]
    refs = set(case["references"])
    missing = [words for words in case["concepts"] if not any(
        word.casefold() in answer.casefold() for word in words)]
    return dict(returned=bool(answer), missing_concepts=missing,
                target_retrieved=bool(refs & candidates) if refs else None,
                target_cited=bool(refs.intersection(shown_ids)) if refs else None,
                unknown_ids=sorted(raw_ids - candidates), displayed_ids=shown_ids,
                abstained_without_citations=quality.abstention(displayed) and not shown_ids
                if case["unanswerable"] else None)


def quiz_checks(reply, entries, kept_questions=None, limit=None):
    """按原数组下标保留格式错误和被拦截的题，避免坏题消失后误套评分。"""
    raw = llm._json_scan(reply)
    items = raw if isinstance(raw, list) else [raw] if isinstance(raw, dict) else []
    known = {entry["id"]: entry for entry in entries}
    accepted = []
    rows = []
    for obj in items:
        parsed = llm.parse_question_json(json.dumps(obj)) if isinstance(obj, dict) else None
        if not parsed:
            rows.append(dict(valid=False, quotes_match=False, issue="单选题结构或答案无效"))
            continue
        q = parsed[0]
        ids = set(q["citation_ids"])
        quotes = q.get("evidence_quotes", {})
        match = bool(ids) and set(quotes) == ids and all(
            key in known and evidence.supports_quote(known[key], value) for key, value in quotes.items())
        verified, issue = quality.verified_quiz(q, entries)
        if not issue:
            issue = quality.repeat_issue(verified, accepted)
        if not issue and len(accepted) >= (PER_SECTION if limit is None else limit):
            issue = "超出本组题量"
        if not issue:
            accepted.append(verified)
            if kept_questions is not None:
                kept_questions.append(verified)
        rows.append(dict(valid=True, unknown_ids=sorted(ids - known.keys()),
                         quotes_match=match, issue=issue))
    return rows


def review_results(rows, ratings):
    """仅对有原始输出且已经逐项审阅的样本统计三项评分。"""
    scores = []
    for key, row in rows.items():
        if key not in ratings or not row.get("returned", True):
            continue
        *values, reason = ratings[key]
        if len(values) != 3 or not all(x in (0, 1) for x in values) or not reason:
            raise ValueError(f"{key} 的审阅记录格式错误")
        row["review"] = dict(zip(AXES, values), reason=reason)
        scores.append(values)
    return dict(reviewed=len(scores), **{k: sum(s[i] for s in scores) if scores else None
                                        for i, k in enumerate(AXES)})


def score(folder):
    records, fingerprint = read_samples(folder)
    # 只给输入和答卷都完全一致的批次加载审阅结论。
    path = folder / "ratings.json"
    reviews = json.loads((path if path.exists() else RATINGS).read_text("utf8"))
    ratings = (reviews.get(folder.name, {}) if
               reviews.get("fingerprints", {}).get(folder.name) == fingerprint else {})
    answers, questions, groups = {}, {}, {}
    for i, case in enumerate(CASES, 1):
        key = f"a{i}"
        sample, reply = records[key]
        answers[key] = answer_checks(case, reply, sample["evidence"])
    for i, (_, number, _) in enumerate(QUIZZES, 1):
        key = f"q{i}"
        sample, reply = records[key]
        accepted = []
        rows = quiz_checks(reply, sample["evidence"], accepted)
        questions.update({f"{key}.{n}": row for n, row in enumerate(rows, 1)})
        kept = sum(not r["issue"] for r in rows)
        title = sample["course"]
        course = data.KB["courses"].get(title) or {}
        section = next((s for n, s in enumerate(data.course_sections(course), 1)
                        if n == number and s["title"] == sample["query"]), None)
        local = data.supplement_questions(accepted, title, section, PER_SECTION)[kept:] if section else []
        groups[key] = dict(topic=sample["query"], returned=len(rows), kept=kept,
                           missing=max(0, PER_SECTION - len(rows)), local=len(local),
                           practice=sum(q["source"] == "本地实战题" for q in local),
                           unparsable=bool(reply) and llm._json_scan(reply) is None)
    summary = {
        "answers": dict(expected=len(CASES), returned=sum(a["returned"] for a in answers.values()),
                        answerable=sum(not c["unanswerable"] for c in CASES),
                        target_retrieved=sum(a["target_retrieved"] is True for a in answers.values()),
                        target_cited=sum(a["target_cited"] is True for a in answers.values()),
                        **review_results(answers, ratings)),
        "quiz": dict(expected=PER_SECTION * len(QUIZZES), returned=len(questions),
                     valid=sum(q["valid"] for q in questions.values()),
                     quotes_match=sum(q["quotes_match"] for q in questions.values()),
                     **{k: sum(g[k] for g in groups.values()) for k in ("missing", "kept", "local", "practice")},
                     **review_results(questions, ratings)),
    }
    report = dict(fingerprint=fingerprint, summary=summary, answers=answers,
                  quiz=questions, groups=groups)
    (folder / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), "utf8")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["prepare", "score"])
    parser.add_argument("run_name")
    args = parser.parse_args()
    if not re.fullmatch(r"[a-zA-Z0-9_-]+", args.run_name):
        parser.error("批次名仅支持字母、数字、下划线和短横线")
    folder = BASE / args.run_name
    if args.action == "prepare":
        prepare(folder)
    else:
        result = score(folder)
        print(json.dumps(result["summary"], ensure_ascii=False, indent=2))
        print(folder / "report.json")
        if not any(s["reviewed"] for s in result["summary"].values()):
            print("本批次无匹配的审阅记录，语义评分暂不可用。")
