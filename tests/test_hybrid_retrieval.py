"""混合召回、范围过滤、模型降级和来源校验，不需模型权重或 API Key。"""
import math
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from core import data, local_models, retrieval


def record(key, text):
    """产生带有本地定位的最小原文记录。"""
    return dict(id=key, section="例题", marker="第 1 段", text=text, course="检索")


class HybridTests(unittest.TestCase):
    def setUp(self):
        """这些固定模拟值对应完整 BGE 接口，不依赖机器能否找到权重。"""
        model = patch.object(retrieval, "MODELS", local_models.MODELS)
        model.start()
        self.addCleanup(model.stop)

    def test_bm25_idf_length_saturation_and_case(self):
        """同词的稀有度、长度归一化、词频饱和都参与打分。"""
        self.assertEqual(retrieval.bm25("x", []), [])
        a, b, c, d = retrieval.bm25("重排 BGE", ["重排", "重排 重排", "重排 长长长长长", "bge"])
        self.assertGreater(b, a)
        self.assertLess(b, 2*a)
        self.assertLess(c, a)
        self.assertGreater(d, a)
        self.assertAlmostEqual(retrieval.bm25("bge", ["bge", "sql"])[0], math.log(2))

    def test_dual_recall_and_rerank(self):
        """没有字面交集的片段可单靠向量召回，交叉编码器允许改序。"""
        rows = [record("original-1", "编造事实"), record("guide-2", "模型幻觉的诱因")]
        with patch.object(retrieval.MODELS, "scores", side_effect=[[.05, .88], [-6, 4]]) as score:
            got = retrieval.search(rows, "编造事实", ["编造"])
        self.assertEqual([entry["id"] for entry in got], ["guide-2", "original-1"])
        self.assertEqual([c.args[0] for c in score.call_args_list], ["vector", "rerank"])
        self.assertEqual(got[0]["text"], rows[1]["text"])
        self.assertIn("BGE 重排", got[0]["retrieval"])
        self.assertEqual(data.answer_citations("[guide-2] [note-9-2-1]", got), got[:1])

    def test_rrf_consensus(self):
        """多个榜单被召回的候选可以超过仅单路首位的候选。"""
        order, _ = retrieval._shortlist(["code"] * 3, [9, 5, 0], [0, .7, .8], True, set())
        self.assertEqual(order[0], 1)
        self.assertCountEqual(order, [0, 1, 2])

    def test_independent_failures_and_dedup(self):
        """单个阶段故障不阻止另一阶段工作，重复片段只引用一次。"""
        rows = [record("original-1", "向量检索"), record("original-2", "向量检索")]
        for vector, rerank, mode in [
            (None, [1., 2.], "字符向量 · BGE 重排"),
            ([.5, .6], None, "BGE 向量 · 规则重排"),
            (None, None, "字符向量 · 规则重排"),
        ]:
            with patch.object(retrieval.MODELS, "scores", side_effect=[vector, rerank]):
                hits = retrieval.search(rows, "向量检索", ["向量"])
            self.assertEqual(len(hits), 1)
            self.assertIn(mode, hits[0]["retrieval"])

    def test_no_model_no_match(self):
        """无模型文件时不启动推理子进程，无命中时不伪造出处。"""
        with tempfile.TemporaryDirectory() as folder, patch.object(local_models, "ROOT", Path(folder)), \
                patch.object(local_models.subprocess, "Popen") as start:
            self.assertEqual(retrieval.search([record("original-1", "重排")], "SQL", ["sql"]), [])
            start.assert_not_called()

    def test_bad_worker_reply_falls_back(self):
        """返回个数错误或非有限分数都不可用于定位候选。"""
        for reply in ('{"scores":[1,2]}', '{"scores":[NaN]}', '{"error":"RuntimeError"}', '{'):
            worker = local_models.LocalModels()
            with patch.object(Path, "is_file", return_value=True), patch.object(worker, "_start"), \
                    patch.object(local_models, "_exchange", side_effect=lambda p, s, out: out.append(reply)):
                self.assertIsNone(worker.scores("vector", "test", ["test"]))

    def test_scope_before_recall_and_offline_history(self):
        """章节外文本和仅在本机发生的聊天，都不能进入本轮请求。"""
        course = {"summary": {"sections": [
            {"title": "检索", "ts": "00:00", "body": "向量检索介绍"},
            {"title": "部署", "ts": "01:00", "body": "不相干的部署"}]},
            "original": {"segments": [{"ts": "00:03", "text": "检索原文"},
                                      {"ts": "01:01", "text": "不相干的原文"}]}}
        item = {"kb_name": "测试", "name": "测试"}
        history = [{"role": "user", "content": "仅离线可见", "local_only": True}]
        other = record("pdf-7-1-8", "不相干的配套资料")
        with patch.object(data, "KB", {"courses": {"测试": course}}), \
                patch.object(data.st, "session_state", {"chat_msgs": history}), \
                patch.object(data.sources, "_files", return_value=[other]), \
                patch.object(retrieval.MODELS, "scores", return_value=None) as scores:
            _, prompt, entries = data.build_qa_request(item, "检索", "检索")
        self.assertEqual({e["id"] for e in entries}, {"original-1", "guide-1"})
        self.assertNotIn("不相干", str(scores.call_args_list))
        self.assertNotIn("不相干", prompt)
        self.assertNotIn("仅离线可见", prompt)
