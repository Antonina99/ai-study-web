"""自动出题批次回放。不调用模型，不依赖本地课程副本或历史答卷。"""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from core import data
from tests import quiz_benchmark as bench


class QuizBenchmarkTests(unittest.TestCase):
    """验证原始答卷、当时录取和当前回放各自的分母及审阅记录绑定。"""

    def setUp(self):
        """第一节超额返回，第二节无答卷，模拟同节可补一题。"""
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.folder = root / "baseline"
        self.folder.mkdir()
        cases = [("a", 1, "job"), ("a", 2, "job")]
        sections = [{"title": "主题一"}, {"title": "主题二"}]
        self.ratings = root / "ratings.json"
        self.enter_patch(patch.multiple(bench, BASE=root, BATCHES={"baseline": cases}, RATINGS=self.ratings))
        self.enter_patch(patch.multiple(data, COURSE_INDEX=[{"id": "a", "kb_name": "课程"}],
                                        KB={"courses": {"课程": {}}}))
        self.enter_patch(patch.object(data, "course_sections", return_value=sections))
        self.supplement = self.enter_patch(patch.object(
            data, "supplement_questions", side_effect=lambda kept, *_: (kept + [{}])[:bench.COUNT]))
        text = "在这个示例中，向量数据库保存文档的稠密表示。"
        entry = dict(id="guide-1", text=text, course="课程", marker="第一节", section="导读")
        for i, section in enumerate(sections, 1):
            sample = dict(name=f"{i:02d}", course="a", section=i, career="job",
                          title=section["title"], evidence=[entry])
            (self.folder / f"{i:02d}.input.json").write_text(json.dumps(sample), "utf8")
        valid = dict(source_id="guide-1", quote=text, answer_text="向量数据库",
                     distractors=["文本编辑器", "消息队列", "渲染引擎"])
        self.reply = self.folder / "01.response.txt"
        self.reply.write_bytes(json.dumps([{}, valid, valid, {}]).encode() + b"\r\n")
        self.digest = hashlib.sha256(b"".join((self.folder / name).read_bytes() for name in
                                             ("01.input.json", "01.response.txt", "02.input.json"))).hexdigest()
        ratings = {"01-1": ["0000", "格式错误"], "01-2": ["1111", "符合"], "01-3": ["1101", "备选重叠"]}
        self.saved = dict(sha256=self.digest, ratings=ratings, accepted=["01-2", "01-3"], supplements=1)
        self.ratings.write_text(json.dumps({"baseline": self.saved}), "utf8")

    def enter_patch(self, patcher):
        """将临时替换的课程对象在测试结束后还原，兼容 Python 3.10。"""
        self.addCleanup(patcher.stop)
        return patcher.start()

    def test_scores_by_original_index_and_keeps_missing_requests(self):
        """非法结构和重复题保留原始下标，补题不计入四项语义分。"""
        report = bench.score("baseline")
        self.assertEqual(report["sha256"], self.digest)
        self.assertEqual(report["requested"], 6)
        self.assertEqual(report["missing_responses"], ["02"])
        raw = report["raw"]
        self.assertEqual((raw["count"], raw["missing"], raw["reviewed"]), (4, 3, 3))
        self.assertEqual([raw[axis] for axis in bench.AXES], [2, 2, 1, 2])
        self.assertEqual(report["historical"]["unfilled"], 3)
        current = report["replay"]
        self.assertEqual(current["accepted"], ["01-2"])
        self.assertEqual((current["all_pass"], current["supplements"], current["unfilled"]), (1, 2, 3))
        self.assertEqual(self.supplement.call_args.args[2]["title"], "主题二")
        self.assertNotIn("向量数据库", json.dumps(report, ensure_ascii=False))

    def test_changed_bytes_disable_historical_marks(self):
        """仅换行发生变化也不能套用过往审阅结论。"""
        self.reply.write_bytes(self.reply.read_bytes().replace(b"\r\n", b"\n"))
        report = bench.score("baseline")
        self.assertIsNone(report["historical"])
        self.assertIsNone(report["raw"]["accuracy"])
        self.assertEqual(report["replay"]["reviewed"], 0)
        self.assertEqual(report["replay"]["accepted"], ["01-2"])

    def test_bad_rating_is_rejected(self):
        """不允许把无效维度、错位编号计入已复核样本。"""
        for key, bits in (("01-2", "1112"), ("99-1", "1111")):
            saved = {**self.saved, "ratings": {key: [bits, "理由"]}}
            self.ratings.write_text(json.dumps({"baseline": saved}), "utf8")
            with self.subTest(key=key), self.assertRaises(ValueError):
                bench.score("baseline")
