"""章节范围、摘录边界及语义歧义的回归。所有模型返回均为本地构造。"""
import json
import unittest
from unittest.mock import patch

from core import data, llm, quality, quiz_sources
from tests.test_extractive_quiz import article, generate, sample
from tests.test_quiz_edges import verify


class QuizScopeTests(unittest.TestCase):
    def test_generic_title_overlap_does_not_admit_other_chapters(self):
        """单个泛词和重叠的二元词均不能独立确定来源。"""
        cases = [
            ("表格计算交给代码", "表格由工具执行代码来计算距离。", "编程工具可以提供低代码搭建。"),
            ("跨会话案例与交接", "此案例由下次会话接手未完成的任务。", "投顾助手案例要考虑紧急程度。"),
            ("上下文学习与参数", "上下文学习可利用示例回答问题。", "评估示例检查回答是否有上下文支持。"),
        ]
        for title, guide, text in cases:
            with self.subTest(title=title):
                entries = [article(guide), article(text, "pdf-1-1-2", summary_only=True)]
                got = quiz_sources.select(entries, {"title": title})
                self.assertEqual([e["id"] for e in got], ["guide-3"])
                self.assertNotIn(text, quiz_sources.prompt_text(got))
                self.assertIs(quiz_sources.select(entries, None), entries)

    def test_valid_summary_cannot_cite_another_sentence_on_same_page(self):
        """候选页中未入选的句子即使逐字存在，也不能产生题目。"""
        guide = article("前缀缓存可以复用相同前缀计算过的键值。")
        good = "前缀缓存会减少重复的计算。"
        bad = "另一示例用哈希表统计订单数量。"
        pdf = article(good + bad, "pdf-1-2-31", summary_only=True)
        entries = quiz_sources.select([guide, pdf], "前缀缓存")
        self.assertEqual(entries[1]["quiz_sentences"], [good])
        wrong = sample(pdf, "哈希表", ["栈", "队列", "集合"])
        valid = sample(pdf, "前缀缓存", ["模型蒸馏", "解码采样", "模型训练"])
        q, = generate(entries, [{**wrong, "quote": bad}, {**valid, "quote": good}])
        self.assertEqual(q["citations"], [{**pdf, "quote": good}])
        self.assertIn("来源摘要", q["q"])

    def test_reviewed_chapter_filters_noisy_transcripts_in_both_views(self):
        """课程页及自测页均不得通过辅助上下文绕过选材。"""
        correct = article("校订：每个原始片段会转换为一个向量。")
        noise = article("文档切片里面的错误音译不宜出题。", "original-51")
        item = next(i for i in data.COURSE_INDEX if i["id"] == "1-2")
        chapter = data.course_sections(data.KB["courses"][item["kb_name"]])[3]
        unit = {**item, "section_title": chapter["title"]}
        answer = sample(correct, "向量", ["频率表", "规则树", "文件名"])
        with patch.object(data, "learning_evidence", return_value=[noise, correct]), \
                patch.object(llm, "call_llm", return_value=json.dumps([answer])) as call:
            for result in (data.generate_practical_quiz_api(noise["text"], "agent_fullstack", 1,
                                                            item, chapter, "mock", "qwen-plus"),
                           data.ai_gen_questions([unit], 1, "mock", "qwen-plus", "agent_fullstack")):
                self.assertEqual(result[0]["question_kind"], "course_ai")
            self.assertEqual(call.call_count, 2)
            for args in call.call_args_list:
                self.assertIn(chapter["title"], args.args[0])
                self.assertNotIn(noise["text"], args.args[0])
                self.assertIn(correct["text"], args.args[0])

    def test_same_sentence_or_target_only_once(self):
        """不同题型复用原句或同一答案时只保留一题。"""
        one = article("任务先经过路由再选择具体的专家模块。")
        two = article("另一种实现同样包含路由和多个分支。", "guide-4")
        choices = ["训练", "降维", "压缩"]
        qs = generate([one, two], [sample(one, "路由", choices),
                                   sample(one, "专家模块", choices, "verify"), sample(two, "路由", choices)])
        self.assertEqual(len(qs), 1)
        self.assertEqual(qs[0]["tested_term"], "路由")

    def test_one_sentence_never_becomes_two_questions(self):
        """仅有一条导读时，不能换空泄题或向章节成绩混入通用题。"""
        entry = article("函数调用让模型提出结构化工具名称与参数，由应用执行。", "guide-1")
        section = {"body": entry["text"], "title": "函数调用"}
        item = {"kb_name": "测试", "section_title": section["title"]}
        course = {"summary": {"sections": [section], "keywords": ["函数调用", "工具", "缓存", "向量库", "RAG"]}}
        raw = sample(entry, "应用", ["模型", "协议", "设备"])
        with patch.object(data, "KB", {"courses": {"测试": course}}), \
                patch.object(data, "learning_evidence", return_value=[entry]), \
                patch.object(llm, "call_llm", return_value=json.dumps(raw)):
            for qs in (data.generate_course_assessment(item, section, "课程", "agent_fullstack", "mock", "m", 2),
                       data.ai_gen_questions([item], 2, "mock", "m", "agent_fullstack")):
                self.assertEqual([q["question_kind"] for q in qs], ["course_ai"])

    def test_ambiguous_statements(self):
        """否定推断、开放列举、分类和可选方式容易产生多解。"""
        for text, term in [
                ("没有验证数据，不能因此推断模型准确率提高。", "准确率提高"),
                ("典型的网络层还包含激活模块。", "激活模块"),
                ("项目把日志片段视为短期状态。", "日志片段"),
                ("上线时需要核对行数、主键及空值记录。", "主键"),
                ("可以用滑动窗口划分一段文本。", "滑动窗口"),
                ("随后引入另一个模型，叫做分类模型。", "分类模型")]:
            with self.subTest(term=term):
                _, issue = verify(text, term, ["固定窗口", "编码器", "分词器"])
                self.assertIn("语境不足", issue)
        self.assertTrue(verify("SSE 用于服务器向客户端发送事件。", "SSE", ["HTTP+SSE", "FTP", "SMTP"])[1])
        self.assertTrue(verify("每轮构造上下文时都要包含用户的最新输入。", "最新输入",
                               ["最后一次输入", "初始配置", "历史摘要"])[1])

    def test_source_check_and_json_array(self):
        """用真实章节确认自检通过，单条有效题不能挤掉原数组其他位置。"""
        self.assertTrue(data.check_quiz_validation()["ok"])
        self.assertEqual(llm._json_scan('输出 [null, {"a":1}]'), [None, {"a": 1}])
