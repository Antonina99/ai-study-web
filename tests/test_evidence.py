import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from core import data, materials, evidence, retrieval


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        models = patch.object(retrieval.MODELS, "scores", return_value=None)
        models.start()
        self.addCleanup(models.stop)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        dest = root / "7"
        dest.mkdir()
        self.pdf = dest / "案例.pdf"
        self.pdf.write_bytes(b"test")
        self.pdf.with_suffix(".pages.json").write_text(json.dumps({
            "sha256": hashlib.sha256(b"test").hexdigest(),
            "pages": ["", "BM25 混合检索课件证据", "无关的显卡选购指南"]
        }), "utf8")
        (dest / "课堂.txt").write_text("BM25 混合检索笔记证据\napi_key='fake-secret'", "utf8")
        (dest / "demo.py").write_text("class BM25:\n    pass", "utf8")
        files = {name: name for name in ["案例.pdf", "课堂.txt", "demo.py"]}
        (root / "index.json").write_text(json.dumps({"7": {"title": "7-检索", "files": files}}), "utf8")
        self.item = {"name": "检索", "kb_name": "检索"}
        self.section = {"title": "BM25", "ts": "00:00", "body": "BM25 检索导读内容"}
        course = {"summary": {"keywords": ["BM25"], "sections": [
            self.section, {"title": "显卡", "ts": "01:00", "body": "显卡选购指南"}]},
            "original": {"segments": [{"ts": "00:01", "text": "BM25 检索原文内容"},
                                      {"ts": "01:01", "text": "显卡选购指南"}]}}
        for obj, key, value in [
            (materials, "FILES", root), (materials, "LINKS", {"检索": {"lessons": ["7"]}}),
            (data, "KB", {"courses": {"检索": course}}),
            (data.st, "session_state", {"api_key": "mock", "chat_msgs": []})
        ]:
            ctx = patch.object(obj, key, value)
            ctx.start()
            self.addCleanup(ctx.stop)

    def test_qa_and_scope(self):
        _, prompt, entries = data.build_qa_request(self.item, "BM25", self.section)
        self.assertEqual({e["id"] for e in entries},
                         {"original-1", "guide-1", "pdf-7-1-2", "note-7-2-1", "code-7-3-1"})
        for label in ("案例.pdf", "第2页", "第1–2行", "demo.py", "课堂.txt"):
            self.assertIn(label, prompt)
        self.assertNotIn("显卡", prompt)
        self.assertNotIn("fake-secret", prompt)
        answer = data.sanitize_answer_citations("[pdf-7-1-2] [note-7-2-99] [original-2] [pdf-7-1-2]", entries)
        self.assertNotIn("99", answer)
        self.assertEqual([e["id"] for e in data.answer_citations(answer, entries)], ["pdf-7-1-2"])
        self.pdf.write_bytes(b"changed")
        self.assertFalse(any(e["id"].startswith("pdf") for e in data.learning_evidence(self.item)))
        self.assertFalse(list(evidence._files("其他课程")))

    def test_both_quizzes(self):
        career = next(iter(data.CAREER_DIRECTIONS))
        q = {"q": "导读和代码定义了哪种方法？", "options": ["BM25","RRF","DPR","TF-IDF"], "answer": 0}
        reply = json.dumps([{**q, "citation_ids": ["pdf-7-1-99"]},
                            {**q, "citation_ids": ["guide-1", "code-7-3-1"],
                             "evidence_quotes": {"guide-1": "BM25 检索导读内容",
                                                 "code-7-3-1": "class BM25:"}}])
        with patch.object(data.llm, "call_llm", return_value=reply) as call, \
                patch.object(data, "get_cleaned", return_value=None):
            for result in (data.generate_practical_quiz_api("检索", career, item=self.item),
                           data.ai_gen_questions([self.item], 2, "mock", "mock", career)):
                self.assertEqual(len(result), 1)
                self.assertEqual([e["id"] for e in result[0]["citations"]], ["guide-1", "code-7-3-1"])
            self.assertEqual(call.call_count, 2)
            for args in call.call_args_list:
                for label in ("pdf-7-1-2", "guide-1", "note-7-2-1", "code-7-3-1", "original-1"):
                    self.assertIn(label, args.args[0])
