"""模型出题的结构、判分和引用边界。仅使用固定 JSON 和模拟模型。"""
import json
import unittest
from unittest.mock import patch

from core import data, llm


class QuizValidationTests(unittest.TestCase):
    """不允许模型格式错误静默改变正确答案。"""

    base = {"q": "哪种方法基于词频？", "options": ["向量", "BM25", "重排", "蒸馏"]}

    def test_letter_numeric_and_alias(self):
        """单题、代码块和字段别名使用同一套答案下标。"""
        for key in ("answer", "answer_index"):
            for value in (1, "1", "B", " b "):
                with self.subTest(key=key, value=value):
                    raw = {"question": self.base["q"], "choices": self.base["options"],
                           "explanation": "参考词频", key: value}
                    q, = llm.parse_question_json("```json\n" + json.dumps(raw) + "\n```")
                    self.assertEqual(q["answer"], 1)
                    self.assertEqual(q["explain"], "参考词频")

    def test_invalid_answers_are_never_guessed(self):
        """越界、冲突、缺失或类型错误都不能通过判分。"""
        for fields in [{}, {"answer": 1, "answer_index": "C"}, {"answer_index": "9"}] + [
            {"answer": value} for value in
            (-1, 4, 100, "4", "-1", "AB", "", "1.5", False, True, None, 1.0, {}, [])
        ]:
            with self.subTest(fields=fields):
                self.assertIsNone(llm.parse_question_json(json.dumps({**self.base, **fields})))

    def test_duplicate_and_bad_structure(self):
        """带不同选项标签的同一内容也判作重复，错误结构不转为文本。"""
        valid = {**self.base, "answer": 1}
        for bad in [
            {"q": " \n "}, {"q": {}}, {"analysis": "错误"}, {"analysis": {"correct_reason": []}},
            {"explain": {}}, {"citations": 3}, {"citation_ids": [{}]}, {"options": "ABCD"},
            {"options": ["甲", "乙", "丙"]}, {"options": ["甲", "乙", "丙", "丁", "戊"]},
            {"options": ["A. BM25", "B、bm25", "丙", "丁"]},
            {"options": ["B. 乙", "A. 甲", "C. 丙", "D. 丁"]},
            {"options": ["甲", "乙", "丙", "甲"]}, {"options": ["甲", "乙", "丙", "D. "]},
            {"options": ["甲", "乙", {}, "丁"]},
        ]:
            with self.subTest(bad=bad):
                self.assertIsNone(llm.parse_question_json(json.dumps({**valid, **bad})))

    def test_mixed_batch_preserves_grade_and_uses_local_citations(self):
        """坏题不拖累好题，洗牌后正确文本和本地出处保持一致。"""
        entry = {"id": "guide-1", "course": "检索", "section": "导读", "marker": "第1节",
                 "text": "BM25 用词频进行评分。"}
        valid = {**self.base, "options": ["A. 向量", "B、BM25", "C）重排", "D: 蒸馏"],
                 "answer": "B", "answer_index": "1",
                 "evidence_quotes": {"guide-1": entry["text"]},
                 "citations": [{"id": "guide-1", "text": "伪造的正文"}, "guide-1"]}
        reply = json.dumps([{**valid, "answer": ""}, {**valid, "citation_ids": "guide-99"}, valid])
        with patch.object(llm, "call_llm", return_value=reply):
            got = data.generate_practical_quiz("检索", next(iter(data.CAREER_DIRECTIONS)),
                                              "mock", "mock", num_q=1, evidence=[entry])
        q, = got
        self.assertEqual(q["options"][q["answer"]], "BM25")
        self.assertEqual(q["citations"], [{**entry, "quote": entry["text"]}])
