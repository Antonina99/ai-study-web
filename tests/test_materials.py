import unittest
from pathlib import Path

from core import materials as m


class MaterialsTest(unittest.TestCase):
    def test_links(self):
        self.assertEqual(41, len(m.LESSONS))
        for title, link in m.LINKS.items():
            self.assertEqual(3, len(link["tips"]))
            self.assertTrue(set(link["lessons"]) <= m.LESSONS.keys())
            if link["exact"]:
                self.assertEqual(link["exact"], link["lessons"][0])
        self.assertEqual("10", m.LINKS["7.Function Calling与MCP"]["exact"])
        self.assertNotEqual(m.LINKS[next(t for t in m.LINKS if t.startswith("12."))],
                            m.LINKS[next(t for t in m.LINKS if t.startswith("13."))])

    def test_filter(self):
        self.assertEqual("print(1)\n# [敏感配置已省略]", m.redact("print(1)\napi_key = 'example'"))

    @unittest.skipUnless((m.FILES / "index.json").exists(), "未导入本地资料")
    def test_files(self):
        catalog = m.catalog()
        self.assertEqual(m.LESSONS.keys(), catalog.keys())
        for number, lesson in catalog.items():
            paths = [m.FILES / number / name for name in lesson["files"]]
            self.assertTrue({".txt", ".pdf"} <= {p.suffix for p in paths})
            self.assertEqual(set(m.LESSONS[number][1]), {p.stem for p in paths if p.suffix == ".py"})
            for path in paths:
                if path.suffix == ".pdf":
                    with path.open("rb") as stream:
                        self.assertEqual(b"%PDF", stream.read(4))
                else:
                    self.assertTrue(path.read_text(encoding="utf8").strip())

    @unittest.skipUnless((m.FILES / "index.json").exists(), "未导入本地资料")
    def test_switch_and_jump(self):
        from streamlit.testing.v1 import AppTest
        app = AppTest.from_file(str(Path(__file__).parents[1] / "app.py"), default_timeout=60).run()
        key = "materials_" + app.session_state["current_course"]["id"]
        app.selectbox(key=key).select("8").run()
        app.selectbox(key=key + "_8").select("retrieval.py").run()
        self.assertTrue(any("class HybridRetriever" in block.value for block in app.code))
        app.selectbox(key=key + "_8").select("1-项目实战：企业知识库.pdf").run()
        self.assertFalse(app.exception)
        app.button(key=key + "_goto_1-2").click().run()
        self.assertEqual("1-2", app.session_state["current_course"]["id"])
        self.assertEqual("5", app.selectbox(key="materials_1-2").value)
