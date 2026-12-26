"""助教的离线检索与智能自测降级，不访问外部模型或练习数据。"""

import unittest
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

from core import data, llm
from views import tab2_quiz, tab3_assistant


COURSE = {"id": "demo", "name": "检索", "kb_name": "检索"}
SOURCE = {"course": "检索", "section": "教材.pdf", "marker": "第8页",
          "id": "pdf-7-1-8", "text": "召回与重排"}


class OfflineViewsTests(unittest.TestCase):
    def test_offline_question_and_scope_change(self):
        """无密钥可输入问题并看到出处，切换章节清空本地结果。"""
        app = AppTest.from_string("from views.tab3_assistant import render_tab3\nrender_tab3()")
        app.session_state["current_course"] = COURSE
        with patch.object(data, "learning_evidence", return_value=[SOURCE]) as lookup, \
                patch.object(llm, "call_llm") as chat:
            app.run(timeout=15)
            self.assertFalse(app.exception)
            self.assertFalse(app.button(key="assistant_quick_0").disabled)
            app.chat_input(key="assistant_chat_input").set_value("如何重排？").run(timeout=15)
            self.assertFalse(app.exception)
            lookup.assert_called_once_with(COURSE, "如何重排？", None)
            chat.assert_not_called()
            self.assertTrue(any("教材.pdf" in x.value and "第8页" in x.value for x in app.text))
            self.assertTrue(any(x.value == SOURCE["text"] for x in app.code))
            messages = app.session_state["chat_msgs"]
            self.assertEqual(len(messages), 2)
            self.assertTrue(all(msg.get("local_only") for msg in messages))
            app.session_state["current_section"] = {"title": "新范围", "ts": "01:00"}
            app.run(timeout=15)
            self.assertEqual([], app.session_state["chat_msgs"])

    def test_reuse_evidence_after_timeout(self):
        """请求失败时复用已有本地片段，不回显服务错误。"""
        with patch.object(data, "build_qa_request", return_value=("system", "prompt", [SOURCE])), \
                patch.object(data, "learning_evidence") as lookup, \
                patch.object(llm, "call_llm", side_effect=TimeoutError("secret-value")):
            result = tab3_assistant._reply(COURSE, "问题", None, "mock", "mock")
        lookup.assert_not_called()
        self.assertTrue(result["local_only"])
        self.assertEqual(result["evidence"], [SOURCE])
        self.assertNotIn("secret-value", result["content"])

    def test_quiz_fallback_on_retrieval_error(self):
        """自测上下文构造失败时仍能取得所需数量的通用题目。"""
        app = AppTest.from_string(
            "from core import data\nfrom views.tab2_quiz import generate_quiz\n"
            "generate_quiz([{'kb_name': '检索'}], 3, next(iter(data.CAREER_DIRECTIONS)))"
        )
        app.session_state["api_key"] = "mock"
        with patch.object(tab2_quiz.data, "ai_gen_questions", side_effect=OSError) as generate:
            app.run(timeout=15)
        self.assertFalse(app.exception)
        generate.assert_called_once()
        self.assertEqual(len(app.session_state["quiz"]), 3)
        self.assertFalse(any(q.get("citations") for q in app.session_state["quiz"]))
