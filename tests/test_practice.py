"""实战题的真实导读绑定、失效保护与洗牌判分。"""
import json
import unittest
from unittest.mock import patch

from core import data, practice


class PracticeTests(unittest.TestCase):
    def test_all_cases_have_live_sources_and_stable_grades(self):
        """题库中每一题都能在仓库公开的导读中定位，且经过洗牌仍能正确判分。"""
        bank = json.loads(practice.BANK.read_text("utf8"))
        stems = set()
        for title, groups in bank.items():
            course = data.KB["courses"][title]
            whole = practice.questions(course, title)
            self.assertEqual(len(whole), sum(map(len, groups.values())))
            for key, examples in groups.items():
                section = data.course_sections(course)[int(key.split("-")[1]) - 1]
                questions = practice.questions(course, title, section)
                self.assertEqual(len(questions), len(examples))
                for q in questions:
                    self.assertNotIn(q["q"], stems)
                    stems.add(q["q"])
                    source, = q["citations"]
                    self.assertEqual(source["course"], title)
                    self.assertEqual(source["id"], key)
                    self.assertIn(source["quote"], section["body"])
                    self.assertEqual(q["source"], "本地实战题")
                    correct = q["options"][q["answer"]]
                    with patch.object(data.random, "shuffle", side_effect=lambda z: z.reverse()):
                        shuffled = data.shuffle_question(q)
                    self.assertEqual(shuffled["options"][shuffled["answer"]], correct)
                    self.assertEqual(shuffled["analysis"], q["analysis"])
        self.assertGreaterEqual(len(stems), 12)

    def test_missing_or_changed_source_and_wrong_scope(self):
        """题目失去本节依据或复核标记后，不能再按原出处展示。"""
        title = next(iter(practice._bank()))
        course = data.KB["courses"][title]
        self.assertTrue(practice.questions(course, title))
        self.assertFalse(practice.questions({**course, "reviewed_assets": None}, title))
        changed = {"reviewed_assets": True, "summary": {"sections": [
            {"body": "导读内容已改版"} for _ in data.course_sections(course)]}}
        self.assertFalse(practice.questions(changed, title))
        self.assertFalse(practice.questions(course, title, {"title": "找不到这个章节"}))

    def test_malformed_or_mutated_choices(self):
        """错误下标和重复选项不可参与判分，页面修改不会回写题库。"""
        title = next(iter(practice._bank()))
        course = data.KB["courses"][title]
        original = practice.questions(course, title)[0]
        original["options"].clear()
        self.assertEqual(len(practice.questions(course, title)[0]["options"]), 4)
        key = original["citations"][0]["id"]
        sample = practice._bank()[title][key][0]
        invalid = [{**sample, "answer": True}, {**sample, "answer": 4},
                   {**sample, "options": ["a", "A", "b", "c"]}, None]
        with patch.object(practice, "_bank", return_value={title: {key: invalid}}):
            self.assertEqual(practice.questions(course, title), [])
