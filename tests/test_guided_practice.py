"""缺题时的本地导读填空只使用所选章节的原句。"""
import unittest

from core import evidence, quality


class GuidedPracticeTests(unittest.TestCase):
    def setUp(self):
        self.section = {
            "title": "路由与检索", "ts": "01:20",
            "body": "选取资料时可以参考用户的业务查询，并检查匹配条件。"
                    "用标准的向量检索补足候选内容，有助于覆盖更多近义表述。"
        }
        self.course = {"summary": {
            "keywords": ["RAG", "Embedding", "元数据", "切片", "重排序"],
            "sections": [
                {"title": "其他章节", "ts": "00:00", "body": "RAG 通过检索辅助生成，实战中需检查检索结果。"},
                self.section,
            ],
        }}

    def questions(self, count=5):
        return list(quality.guided_practice(self.course, "测试课", self.section, count))

    def test_scoped_reversible_blanks_and_limits(self):
        questions = self.questions()
        self.assertEqual(len(questions), 2)
        self.assertEqual(self.questions(1), questions[:1])
        self.assertEqual(self.questions(0), [])
        self.assertEqual(len({q["q"] for q in questions}), 2)
        for q in questions:
            term = q["options"][q["answer"]]
            self.assertEqual(len({option.casefold() for option in q["options"]}), 4)
            self.assertEqual(q["source"], "导读填空题（本地补题）")
            self.assertNotIn(term.casefold(), q["q"].casefold())
            self.assertEqual(q["q"].split("\n\n", 1)[1].replace("____", term), q["explain"])
            citation, = q["citations"]
            self.assertEqual(citation["id"], "guide-2")
            self.assertEqual(citation["quote"], q["explain"])
            self.assertTrue(evidence.supports_quote(citation, citation["quote"]))

    def test_repeated_terms_case_duplicates_and_token_boundaries(self):
        self.course["summary"]["keywords"] = ["MCP", "mcp", " SSE ", "sse", "RAG", "SFT", "BM25"]
        sentence = "MCP 支持多类能力，应用可以通过 MCP 连接本地服务。"
        self.section["body"] = ("FastMCP 是课堂使用的一个工具开发框架示例。"
                                "这个演示比较了 MCP 和 mcp 的大小写写法。"
                                + sentence * 2)
        q, = self.questions()
        self.assertEqual(q["q"].count("____"), 2)
        self.assertEqual(q["explain"], sentence)
        self.assertNotIn("mcp", q["q"].casefold())
        self.assertEqual(len({option.strip().casefold() for option in q["options"]}), 4)

    def test_skip_partial_or_unreliable_questions(self):
        self.section["body"] = "首先选择模型再调整参数，同时记录每次测试的结果。"
        self.assertEqual(self.questions(), [])
        self.section["body"] = "RAG 在生成回答之前检索相关资料，为回答提供依据。"
        self.course["summary"]["keywords"] = ["RAG", "SFT", "sft", "BM25"]
        self.assertEqual(self.questions(), [])
        self.assertEqual(list(quality.guided_practice(self.course, "测试课", {"ts": "09:00"}, 2)), [])

    def test_other_valid_completion_is_never_a_distractor(self):
        self.section["body"] = ("课程用一个小型示例演示如何应用 RAG 完成任务。"
                                "课程用一个小型示例演示如何应用 Embedding 完成任务。")
        question, = self.questions()
        self.assertNotIn("Embedding", question["options"])
