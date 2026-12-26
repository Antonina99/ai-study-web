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

    def test_rates_require_independent_complete_review(self):
        """旧批次无合格清单、评分不完整、指纹变化时均只计算可直接观察的录取率。"""
        for saved in (self.saved, {**self.saved, "eligible": ["01-2"]},
                      {**self.saved, "eligible": ["01-2"], "sha256": "changed"}):
            self.ratings.write_text(json.dumps({"baseline": saved}), "utf8")
            report = bench.score("baseline")
            self.assertIsNone(report["raw"]["candidate_pass_rate"])
            self.assertEqual(report["raw"]["return_rate"], 3 / 6)
            self.assertEqual(report["replay"]["request_pass_rate"], 1 / 6)
            self.assertEqual(report["replay"]["candidate_pass_rate"], 1 / 4)
            for subset in (report["historical"], report["replay"]):
                if subset is not None:
                    for key in ("tp", "fp", "fn", "tn", "false_reject_rate", "false_accept_rate",
                                "precision", "false_reject_ids", "false_accept_ids"):
                        self.assertIsNone(subset[key])

    def test_decisions_ignore_supplements_and_distinguish_duplicates(self):
        """四项全过的重复题不能作为误拦，缺席章节和补题均不形成真假样本。"""
        ratings = {**self.saved["ratings"], "01-3": ["1111", "同组重复"], "01-4": ["0000", "格式错误"]}
        saved = {**self.saved, "ratings": ratings, "eligible": ["01-2"], "accepted": ["01-3"]}
        self.ratings.write_text(json.dumps({"baseline": saved}), "utf8")
        report = bench.score("baseline")
        raw, old, new = report["raw"], report["historical"], report["replay"]
        self.assertEqual((raw["count"], raw["all_pass"], raw["eligible"]), (4, 2, ["01-2"]))
        for subset in (raw, old, new):
            self.assertEqual(subset["request_pass_rate"], 1 / 6)
            self.assertEqual(subset["candidate_pass_rate"], 1 / 4)
        metrics = ("tp", "fp", "fn", "tn", "false_reject_rate", "false_accept_rate", "precision")
        self.assertEqual([old[key] for key in metrics], [0, 1, 1, 2, 1, 1 / 3, 0])
        self.assertEqual([new[key] for key in metrics], [1, 0, 0, 3, 0, 0, 1])
        self.assertEqual(old["false_reject_ids"], ["01-2"])
        self.assertEqual(old["false_accept_ids"], ["01-3"])
        self.assertEqual(new["false_reject_ids"], [])
        self.assertEqual(new["false_accept_ids"], [])

    def test_same_batch_over_under_and_empty_with_partial_review(self):
        """同一份答卷分节返回 4、1、0 题。仅在盲审完整时比较两套规则的误拦。"""
        bench.BATCHES["baseline"].append(("a", 3, "job"))
        data.course_sections.return_value.append({"title": "主题三"})
        sample = json.loads((self.folder / "02.input.json").read_text("utf8"))
        sample.update(name="03", section=3, title="主题三")
        (self.folder / "03.input.json").write_text(json.dumps(sample), "utf8")
        valid = json.loads(self.reply.read_text("utf8"))[1]
        (self.folder / "02.response.txt").write_text(json.dumps([valid]), "utf8")
        (self.folder / "03.response.txt").write_text("[]", "utf8")
        _, digest = bench.read_samples("baseline")
        ratings = {**self.saved["ratings"], "02-1": ["1111", "符合"]}
        saved = dict(sha256=digest, ratings=ratings, accepted=["01-2"], supplements=3,
                     eligible=["01-2", "02-1"])
        for complete in (False, True):
            if complete:
                ratings["01-4"] = ["0000", "格式错误"]
            self.ratings.write_text(json.dumps({"baseline": saved}), "utf8")
            report = bench.score("baseline")
            raw, old, new = report["raw"], report["historical"], report["replay"]
            self.assertEqual((report["requested"], raw["count"], raw["missing"]), (9, 5, 5))
            self.assertEqual(raw["return_rate"], 4 / 9)
            self.assertEqual(raw["request_pass_rate"], 2 / 9 if complete else None)
            self.assertEqual((old["request_pass_rate"], old["candidate_pass_rate"]), (1 / 9, 1 / 5))
            self.assertEqual((new["request_pass_rate"], new["candidate_pass_rate"]), (2 / 9, 2 / 5))
            self.assertEqual(old["false_reject_ids"], ["02-1"] if complete else None)
            self.assertEqual(old["false_reject_rate"], 0.5 if complete else None)
            self.assertEqual(new["false_reject_rate"], 0 if complete else None)
            self.assertEqual(new["tn"], 3 if complete else None)

    def test_zero_denominators_are_explicit(self):
        """无合格题、无不合格题、无录取或无候选时分别处理对应指标。"""
        candidates = {"01-1": ""}
        rejected = bench._decisions([], [], candidates)
        self.assertIsNone(rejected["false_reject_rate"])
        self.assertEqual(rejected["false_accept_rate"], 0)
        self.assertIsNone(rejected["precision"])
        good = bench._decisions(["01-1"], ["01-1"], candidates)
        self.assertIsNone(good["false_accept_rate"])
        self.assertEqual(good["precision"], 1)
        self.assertEqual(bench._pass_rates([], {}, {}), dict(request_pass_rate=None, candidate_pass_rate=None))
        self.reply.unlink()
        report = bench.score("baseline")
        self.assertIsNone(report["replay"]["candidate_pass_rate"])
        self.assertEqual(report["replay"]["request_pass_rate"], 0)
        self.assertEqual(report["missing_responses"], ["01", "02"])

    def test_eligibility_cannot_authorize_failed_or_unknown_candidates(self):
        """独立合格清单只接受有依据的唯一编号，不能以错题充当正例。"""
        ratings = {**self.saved["ratings"], "01-4": ["0000", "格式错误"]}
        for keys in (["01-2", "01-2"], ["01-3"], ["02-1"], "01-2"):
            saved = {**self.saved, "ratings": ratings, "eligible": keys}
            self.ratings.write_text(json.dumps({"baseline": saved}), "utf8")
            with self.subTest(eligible=keys), self.assertRaises(ValueError):
                bench.score("baseline")
