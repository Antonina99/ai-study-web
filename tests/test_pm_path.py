import unittest
from pathlib import Path

from streamlit.testing.v1 import AppTest

from core import data, pm_path


class ProductRouteTests(unittest.TestCase):
    def test_coverage(self):
        courses = {c["id"]: c["kb_name"] for c in data.COURSE_INDEX if c["kb_name"]}
        self.assertEqual(set(courses), set(pm_path.COURSES))
        self.assertEqual(len(pm_path.QUESTIONS), 24)
        for cid, (_, nums, focus, task, _) in pm_path.COURSES.items():
            course = data.KB["courses"][courses[cid]]
            self.assertTrue(course["reviewed_assets"] and focus and task)
            self.assertTrue(1 <= min(nums) <= max(nums) <= len(data.course_sections(course)))
        for question, hint, refs in pm_path.QUESTIONS:
            self.assertTrue(question and hint and refs)
            for ref in refs.split():
                cid, n = ref.split("/")
                self.assertIn(int(n), pm_path.COURSES[cid][1])

    def test_jump(self):
        app = AppTest.from_file(str(Path(__file__).parents[1] / "app.py"), default_timeout=60).run()
        app.sidebar.radio[0].set_value("ai_pm_architect").run()
        app.radio(key="pm_mode").set_value("按面试题找课").run()
        app.selectbox(key="pm_question").select(24).run()
        app.checkbox(key="pm_hint_24").check().run()
        app.button(key="pm_open").click().run()
        self.assertFalse(app.exception)
        self.assertEqual(app.session_state["current_course"]["id"], "3-0")
        self.assertIn("访问权限", app.session_state["current_section"]["title"])
        app.radio(key="pm_mode").set_value("按优先级选课").run()
        app.button(key="pm_open").click().run()
        self.assertFalse(app.exception)
        self.assertIn("Fallback", app.session_state["current_section"]["title"])
