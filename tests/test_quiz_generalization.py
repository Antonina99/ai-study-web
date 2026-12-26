"""跨课程泛化的独立样本边界与常见误拦、漏拦回归。无需外部模型或真实答卷。"""
import unittest
from unittest.mock import patch

from core import data, quality, quiz_sources
from tests import quiz_generalization as gen
from tests.test_extractive_quiz import article, sample, generate
from tests.test_quiz_edges import verify


class GeneralizationTests(unittest.TestCase):
    def test_new_courses_and_chapter_split(self):
        """评测组不碰旧课程，留出集有整门未参与本次优化的课程。"""
        with gen.suite():
            self.assertEqual(sum(len(v) for v in gen.BATCHES.values()), 20)
            self.assertEqual(len(gen.HOLDOUT), 8)
            self.assertTrue({v[0] for v in gen.HOLDOUT} - {v[0] for v in gen.PAIRED})
        for bad in (gen.PAIRED[:1], gen.bench.PAIRED[:1]):
            with patch.object(gen, "HOLDOUT", bad), self.assertRaises(ValueError), gen.suite():
                self.fail("历史课程或重复章节没有被阻止")

    def test_only_substantive_topics_admit_supplements(self):
        """仅共享项目、业务等词的资料不能越界，具体的相符补充仍可选取。"""
        guide = article("评估项目时比较研发投入和业务价值。")
        wrong = article("业务项目需要使用索引进行检索。", "pdf-2-1-3", summary_only=True)
        right = article("研发投入需要和实际价值一起评估。", "note-2-1-1")
        for topic, expected in [("项目与业务", ["guide-3"]),
                                ("项目价值与研发投入", ["guide-3", "note-2-1-1"])]:
            entries = quiz_sources.select([wrong, right, guide], topic)
            self.assertEqual([e["id"] for e in entries], expected)

    def test_dependent_sentences_and_clean_code(self):
        """缺失主语的孤立句不能支撑判分，代码仍能按行引用。"""
        guide = article("客户端连接服务端需要指定传输方式。后者用于处理请求。")
        code = article("client = connect(host)  # 客户端连接服务端", "code-3-1-21")
        selected = quiz_sources.select([guide, code], "客户端连接")
        self.assertNotIn("后者", quiz_sources.prompt_text(selected))
        good = sample(code, "connect", ["join", "run", "stop"])
        bad = sample(guide, "处理请求", ["发送响应", "组织答案", "验证用户"])
        kept = generate(selected, [{**bad, "quote": "后者用于处理请求。"}, good])
        self.assertEqual([q["tested_term"] for q in kept], ["connect"])

    def test_risky_and_anchored_contexts(self):
        """同一术语在开放清单、泛用建议和明确操作中的判分依据不同。"""
        choices = ["延迟", "吞吐量", "维护难度"]
        for text in ["选型时应结合可用性、延迟和成本比较。", "这项服务的目标并非成本。",
                     "各项分别配置数据、精度和成本。"]:
            with self.subTest(text=text):
                self.assertIn("语境不足", verify(text, "成本", choices)[1])
        self.assertFalse(verify("本次试验记录的第一项指标是成本。", "成本", choices)[1])
        self.assertTrue(verify("可用工具甲进行限流，并设置超时。", "工具甲", ["工具乙", "工具丙", "工具丁"])[1])
        self.assertFalse(verify("本次以工具甲的并发许可参数限制请求数。", "工具甲", ["工具乙", "工具丙", "工具丁"])[1])

    def test_lists_with_specific_verification_requirements(self):
        """明确的验证对象与泛泛的可选条件需要分开处理。"""
        valid = "发布前应分别验证构建产物、配置文件和版本标签。"
        choices = ["月度收入", "点击率", "商户数量"]
        self.assertFalse(verify(valid, "版本标签", choices)[1])
        self.assertTrue(verify(valid, "版本标签", ["配置文件", *choices[1:]])[1])
        self.assertTrue(verify("本次任务项包含名称、ID和参数。", "ID",
                               ["task_id", "count", "token"])[1])

    def test_nonexclusive_attributes_and_alternative_formats(self):
        """可同时成立的修饰语和可选格式不能仅靠一处引文决定唯一答案。"""
        for sentence, term, distractors in [
                ("用固定测试集比较两个模型的输出。", "固定测试集", ["分层采样集", "不同测试集", "独立样本"]),
                ("XML是可选的配置文件格式。", "XML", ["TOML", "JSON", "YAML"]),
                ("多个节点都可能需要超时控制。", "超时控制", ["重试", "日志", "告警"]),
                ("完成了接口调试，不代表集成测试已经完成。", "集成测试", ["部署", "压测", "验收"])]:
            with self.subTest(term=term):
                self.assertTrue(verify(sentence, term, distractors)[1])
        self.assertFalse(verify("示例指定 XML 为配置文件格式。", "XML", ["TOML", "JSON", "YAML"])[1])

    def test_full_name_exposed_by_another_stem(self):
        """英文全称已经出现在另一题题干中时应拦截，普通词汇重叠不触发。"""
        a = article("示例中把该格式称为 Simple Data Format。")
        b = article("Simple Data Format 使用逐行记录表示事件。", "guide-4")
        left = sample(a, "Simple Data Format", ["Type List", "Event Data", "Fast Format"])
        right = sample(b, "逐行记录", ["树形节点", "关系表", "元组"])
        for batch in ([left, right], [right, left]):
            self.assertEqual(len(generate([a, b], batch)), 1)
        self.assertFalse(quality.repeat_issue({"q": "查询使用数据库", "tested_term": "索引"},
                                            [{"q": "数据库保存什么", "tested_term": "数据库"}]))

    def test_production_diagnostics(self):
        """发布副本可以在无模型服务时确认两条新增规则。"""
        report = data.check_quiz_validation()
        self.assertTrue(report["ok"])
        self.assertEqual(len(report["results"]), 6)
        self.assertIn("排除跨章资料", " ".join(report["results"]))
        self.assertIn("拦截开放式多解", " ".join(report["results"]))
