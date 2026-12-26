"""质量检查、题目回放和计分的离线回归，不读取实测答卷或访问接口。"""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from core import data, evidence, llm, quality
from tests import quality_benchmark as bench
from views import tab3_assistant

ENTRY = {"id": "guide-3", "text": "函数调用让模型提出结构化工具名称与参数，由应用执行。"}
QUESTION = {"q": "示例中由谁执行函数？", "options": ["模型", "应用", "显卡驱动", "协议"],
            "answer": 1, "citation_ids": ["guide-3"], "evidence_quotes": {"guide-3": ENTRY["text"]}}


class QualityTests(unittest.TestCase):
    def test_source_requests(self):
        rows = [ENTRY, {"id": "note-3-2-1"}, {"id": "note-4-1-1"}, {"id": "original-12"},
                {"id": "code-3-2-1", "section": "案例/4-并发压测.py"},
                {"id": "code-4-2-1", "section": "案例/other.py"}]
        for question, wanted in [
                ("只根据第 3 讲笔记，说明代码中参数", [rows[1]]),
                ("请看 4-并发压测.py 中的函数", [rows[4]]),
                ("根据导读中的代码解释", [ENTRY]),
                ("课堂原文里，怎么举例的？", [rows[3]]),
                ("仅限第 2 讲课件", []),
                ("我想记笔记，如何用 Python 组织代码？", rows)]:
            self.assertEqual(evidence.restrict_sources(rows, question), wanted)

    def test_citation_positions_and_abstention(self):
        answer = "原理 [guide-3 | 虚构第19行] [guide-1–guide-3] [guide-3, guide-4]"
        got = data.finalize_answer(answer, [ENTRY])
        self.assertNotIn("19", got)
        self.assertNotIn("guide-4", got)
        self.assertEqual(data.answer_citations(got, [ENTRY]), [ENTRY])
        answer = "本轮资料未提供测试数值。别的项目[guide-3]。本轮资料未提供该信息。"
        self.assertEqual(data.answer_citations(data.finalize_answer(answer, [ENTRY]), [ENTRY]), [])
        partial = "本轮资料未提供耗时，但说明应用执行函数[guide-3]。"
        self.assertEqual(data.finalize_answer(partial, [ENTRY]), partial)

    def test_no_source_no_answer(self):
        for entries in ([], [ENTRY]):
            with patch.object(data, "build_qa_request", return_value=("system", "prompt", entries)), \
                    patch.object(llm, "call_llm", return_value="猜测值999 [pdf-1-1-1]") as call:
                result = tab3_assistant._reply({}, "资料里有吗", None, "mock", "mock")
            self.assertTrue(result["local_only"])
            self.assertNotIn("999", result["content"])
            self.assertEqual(result["evidence"], entries)
            self.assertEqual(call.call_count, int(bool(entries)))

    def test_verified_and_unverified_quotes(self):
        self.assertFalse(quality.quiz_issue(QUESTION, [ENTRY]))
        self.assertFalse(quality.quiz_issue({**QUESTION, "q": "哪项最符合原文？"}, [ENTRY]))
        for change in [
                {"citation_ids": ["guide-3", "guide-99"]},
                {"evidence_quotes": {}},
                {"evidence_quotes": {"guide-3": "由应用执行，这是最佳方案"}},
                {"analysis": {"correct_reason": "原文说‘显卡执行所有函数’"}},
                {"q": "哪种框架更适合？"}]:
            self.assertTrue(quality.quiz_issue({**QUESTION, **change}, [ENTRY]))
        self.assertTrue(evidence.supports_quote(ENTRY, "名称与参数,\n 由应用执行"))
        self.assertFalse(evidence.supports_quote(ENTRY, "名称与参数，不由应用执行"))

    def test_reorder_reason(self):
        q = {**QUESTION, "analysis": {"correct_reason": "B 正确，选项A错误，C 和 D 不对。"},
             "explain": "选择B。API、CUDA 和 C++ 保持不变。"}
        with patch.object(data.random, "shuffle", side_effect=lambda opts: opts.reverse()):
            shuffled = data.shuffle_question(q)
        self.assertEqual(shuffled["answer"], 2)
        self.assertEqual(shuffled["analysis"]["correct_reason"], "C 正确，选项D错误，B 和 A 不对。")
        self.assertEqual(shuffled["explain"], "选择C。API、CUDA 和 C++ 保持不变。")
        self.assertEqual(q["answer"], 1)
        self.assertTrue(q["analysis"]["correct_reason"].startswith("B "))

    def test_correct_references_pass_and_wrong_readout_fails(self):
        """取实测资料中的固定短句构造正例，错误数值即使引文属实也不能通过。"""
        cases = [
            ("pdf-30-1-108", '短 Prompt（"你好"） 355.5 13.6 14.0 14.8 58.8',
             "表中短提示的首 token 等待多少毫秒？", ["55.5", "355.5", "53.5", "455.5"]),
            ("note-25-3-121", "Step3，LoRA (rank=16)",
             "课堂笔记记录的秩是多少？", ["8", "16", "32", "64"]),
            ("code-10-5-1", 'txt_files = list(desktop_path.glob("*.txt"))',
             "统计桌面文件的匹配模式是什么？", ["*.pdf", "*.txt", "**/*.txt", "*.md"]),
            ("original-230", "之前已经有一段处理过的这个东西，你不要反复处理",
             "使用进度记录能避免什么？", ["加载模型", "反复处理", "选择模型", "写入内容"]),
            ("guide-11", "正温度下，提高temperature会使分布更平缓",
             "提高正温度，概率分布怎样变化？", ["更集中", "更平缓", "不变", "全部归零"]),
        ]
        for key, quote, stem, opts in cases:
            entry = {"id": key, "text": quote, "course": "课程样例", "section": "资料", "marker": key}
            q = dict(q=stem, options=opts, answer=1, citation_ids=[key], evidence_quotes={key: quote})
            with patch.object(llm, "call_llm", return_value=json.dumps([q, q])):
                accepted, = data.generate_practical_quiz("基于课程", "agent_fullstack", "mock",
                                                         "mock", evidence=[entry])
            self.assertEqual(accepted["options"][accepted["answer"]], opts[1])
            self.assertEqual(accepted["citations"][0]["quote"], quote)
            if key.startswith(("pdf", "note")):
                self.assertTrue(quality.quiz_issue({**q, "answer": 0}, [entry]))

    def test_batch_accounting_and_changed_reply(self):
        with tempfile.TemporaryDirectory() as directory, \
                patch.object(bench, "CASES", [bench.CASES[0]]), \
                patch.object(bench, "QUIZZES", [bench.QUIZZES[0]]):
            folder = Path(directory)
            for name in ("a1", "q1"):
                sample = dict(name=name, course="测试", query=bench.CASES[0]["query"], evidence=[ENTRY])
                (folder / f"{name}.input.json").write_text(json.dumps(sample), "utf8")
            response = folder / "q1.response.txt"
            response.write_text(json.dumps([QUESTION, {"answer": 2}]), "utf8")
            digest = bench.read_samples(folder)[1]
            (folder / "ratings.json").write_text(json.dumps({
                "fingerprints": {folder.name: digest}, folder.name: {"q1.1": [1, 1, 1, "已复核"]}}), "utf8")
            result = bench.score(folder)["summary"]
            self.assertEqual(result["answers"]["returned"], 0)
            self.assertEqual(result["quiz"]["returned"], 2)
            self.assertEqual(result["quiz"]["valid"], 1)
            self.assertEqual(result["quiz"]["kept"], 1)
            self.assertEqual(result["quiz"]["accuracy"], 1)
            response.write_text(json.dumps([QUESTION]), "utf8")
            changed = bench.score(folder)["summary"]["quiz"]
            self.assertEqual(changed["missing"], 1)
            self.assertEqual(changed["reviewed"], 0)
            self.assertIsNone(changed["accuracy"])

    def test_mixed_live_and_local_quiz_stays_in_scope(self):
        section = {"title": "函数调用", "ts": "00:00",
                   "body": ENTRY["text"] + "函数调用需要事先声明可用的函数名称和参数含义。"}
        course = {"summary": {"keywords": ["函数调用", "模型", "RAG", "工具链", "缓存", "向量库"],
                              "sections": [section]}}
        item = {"kb_name": "示例", "name": "示例", "section_title": section["title"]}
        entry, = evidence.guides(course, "示例", section)
        q = {**QUESTION, "citation_ids": ["guide-1"], "evidence_quotes": {"guide-1": ENTRY["text"]}}
        with patch.object(data, "KB", {"courses": {"示例": course}}), \
                patch.object(data, "learning_evidence", return_value=[entry]), \
                patch.object(llm, "call_llm", return_value=json.dumps([q])) as chat:
            course_qs = data.generate_course_assessment(item, section, "课程", "agent_fullstack", "mock", "m", 2)
            tab_qs = data.ai_gen_questions([item], 2, "mock", "m", "agent_fullstack")
        self.assertEqual(chat.call_count, 2)
        for qs in (course_qs, tab_qs):
            self.assertEqual([i["question_kind"] for i in qs], ["course_ai", "course_text"])
            self.assertTrue(all(i["citations"][0]["id"] == "guide-1" for i in qs))
            self.assertEqual(len({i["citations"][0]["quote"] for i in qs}), 2)
