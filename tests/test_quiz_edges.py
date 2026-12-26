"""抽取式单选题的等值选项、数字边界和标识符保护，无需真实模型。"""
import json
import unittest

from core import llm, quality


def verify(text: str, term: str, distractors: list[str], source: str = "guide-2"):
    """走真实协议解析与本地证据验证，返回题目和拒绝原因。"""
    raw = dict(source_id=source, quote=text, answer_text=term, distractors=distractors)
    candidate, = llm.parse_question_json(json.dumps(raw))
    return quality.verified_quiz(candidate, [{"id": source, "text": text}])


class QuizEdgeTests(unittest.TestCase):
    """只接受完整且可唯一判分的选项，保持与资料一致的大小写和拼写。"""

    def test_equivalent_measurements(self):
        """相同时间和比例的不同表示不能分别作为答案与干扰项。"""
        for value, equivalent in [
                ("1秒", "1000ms"), ("35ms", "35 毫秒"), ("0.05s", "50ms"),
                ("2分钟", "120秒"), ("1.5ms", "1500μs"), ("50％", "0.5"),
                ("−0.50", "-50%"), ("+.2", "20%")]:
            with self.subTest(value=value, equivalent=equivalent):
                question, issue = verify(f"表中该项的实际记录为 {value}。", value,
                                         [equivalent, "3", "4"])
                self.assertIsNone(question)
                self.assertIn("重复", issue)
        question, issue = verify("此项平均耗时为 1秒。", "1秒", ["1ms", "10秒", "1001ms"])
        self.assertFalse(issue)
        self.assertEqual(question["options"][question["answer"]], "1秒")

    def test_signed_values_and_decimal_fragments(self):
        """带单位的数字不得丢失原始符号或只遮掉部分小数。"""
        for partial in ["20.5°C", "20.5", ".5°C", "5°C", "5", "-20", "-20."]:
            with self.subTest(partial=partial):
                question, issue = verify("设备记录的平均温度为 -20.5°C。", partial,
                                         ["35°C", "21°C", "22°C"])
                self.assertIsNone(question)
                self.assertTrue(issue)
        question, issue = verify("设备记录的平均温度为 -20.5°C。", "-20.5°C",
                                 ["35°C", "21°C", "22°C"])
        self.assertFalse(issue)
        self.assertIn("温度为 ____。", question["q"])

    def test_abbreviation_cannot_be_an_alternative(self):
        """双向检查中文全称与括号里的英文简称，区分正常说明和代码参数。"""
        for text, term, alias in [
                ("通过检索增强生成（RAG）改善回答。", "检索增强生成", "RAG"),
                ("通过 RAG (检索增强生成) 改善回答。", "检索增强生成", "RAG"),
                ("通过检索增强生成（Retrieval-Augmented Generation，RAG）改善回答。", "RAG", "检索增强生成"),
                ("使用大型语言模型（简称 LLM）完成推理。", "大型语言模型", "llm")]:
            with self.subTest(text=text):
                question, issue = verify(text, term, [alias, "微调", "量化"])
                self.assertIsNone(question)
                self.assertIn("别名", issue)
        self.assertFalse(verify("通过检索增强生成（见下图）改善回答。", "检索增强生成",
                                ["蒸馏", "微调", "量化"])[1])
        self.assertFalse(verify("result = run(task)", "run", ["task", "emit", "save"], "code-2-1-3")[1])

    def test_preserve_technical_names(self):
        """抽取式选项中的点号属于源标识符，旧格式的选项序号仍应移除。"""
        choices = ["A.join", "A.split", "C.run", "B.copy"]
        question, issue = verify("result = A.join(rows)", choices[0], choices[1:], "code-2-1-3")
        self.assertFalse(issue)
        self.assertEqual(question["options"], choices)
        self.assertIn("result = ____(rows)", question["q"])
        legacy = {"q": "方法名称是？", "answer": "A",
                  "options": [f"{label}. {value}" for label, value in zip("ABCD", choices)]}
        self.assertEqual(llm.parse_question_json(json.dumps(legacy))[0]["options"], choices)
