"""不依赖构建机的 CPU 索引、来源范围、降级与真实测评入口验收。"""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

from core import data, local_models, materials, portable, retrieval
from tests.quality_benchmark import CASES, QUIZZES


class PortableTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        """模拟全新部署的文件布局，使用真正的发布索引。"""
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.root = Path(tmp.name)
        cls.models = portable.PortableModels()

    def setUp(self):
        """完整模型和原件不可用时不应启动本机子进程。"""
        for override in [patch.object(local_models, "ROOT", self.root),
                         patch.object(materials, "FILES", self.root),
                         patch.object(retrieval, "MODELS", self.models),
                         patch.object(local_models.LocalModels, "_start", side_effect=AssertionError)]:
            override.start()
            self.addCleanup(override.stop)

    def test_live_probe(self):
        """从真实资料取三个样本并检验两个推理阶段均有输出。"""
        self.assertIsInstance(retrieval.select_models(), portable.PortableModels)
        report = data.check_retrieval()
        self.assertTrue(report["ok"], report)
        self.assertIn("蒸馏 Rerank", report["method"])
        self.assertIn("代码解读", report["results"][2])

    def test_scores_are_query_dependent(self):
        """核对真实向量和重排器对不同问题有区分度。"""
        docs = ["代码编写测试用例", "向量数据库检索文档"]
        for op in ("vector", "rerank"):
            a = self.models.scores(op, "代码测试", docs)
            b = self.models.scores(op, "向量检索", docs)
            self.assertTrue(np.isfinite([a, b]).all())
            self.assertGreater(a[0], a[1])
            self.assertGreater(b[1], b[0])

    def test_cloud_sources(self):
        """评估问题的预选证据须保留，摘要不得混同于原件。"""
        items = {s["id"]: s for s in data.COURSE_INDEX}
        for case in CASES:
            if case["unanswerable"]:
                continue
            hits = data.learning_evidence(items[case["course_id"]], case["query"])
            self.assertTrue(set(case["references"]) & {e["id"] for e in hits[:5]}, case["course_id"])
            for e in hits:
                if e["id"].startswith(("pdf-", "note-", "code-")):
                    self.assertTrue(e["summary_only"])
        for key, number, career in QUIZZES:
            item = items[key]
            section = data.course_sections(data.KB["courses"][item["kb_name"]])[number - 1]
            qs = data.generate_course_assessment(item, section, "课程", career, "", "mock", 2)
            self.assertEqual(len(qs), 2)
            for q in qs:
                self.assertEqual(q["source"], "本地实战题")
                self.assertEqual(q["citations"][0]["id"], f"guide-{number}")

    def test_missing_or_corrupt_index_reports_degradation(self):
        """读不到有效模型时仍能检索，不能显示已通过神经重排的状态。"""
        path = self.root / "bad.npz"
        for file in (self.root / "missing.npz", path):
            path.write_bytes(b"broken")
            with patch.object(retrieval, "MODELS", portable.PortableModels(file)):
                result = data.check_retrieval()
            self.assertFalse(result["ok"])
            self.assertIn("字符向量", result["method"])
            self.assertIn("规则重排", result["method"])
