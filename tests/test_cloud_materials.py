"""检查可发布摘要的定位和课程边界，无需模型或第 19 期原件。"""
import json
from pathlib import Path
import re
import unittest
from unittest.mock import patch

from core import cloud_materials, materials


class CloudMaterialTests(unittest.TestCase):
    """校验所有云端记录，防止 JSON 重复编号被覆盖或条目被静默忽略。"""

    @classmethod
    def setUpClass(cls):
        """按键值对读取清单，保留 JSON 内可能存在的重复编号。"""
        cls.pairs = json.loads(cloud_materials.INDEX.read_text("utf8"), object_pairs_hook=list)

    def test_public_metadata(self):
        """文件名不得带原目录，页号及行号严格对应编号中的偏移量。"""
        files = {}
        self.assertEqual(len(dict(self.pairs)), len(self.pairs))
        suffixes = {"code": ".py", "pdf": ".pdf", "note": ".txt"}
        for key, row in self.pairs:
            with self.subTest(source=key):
                self.assertRegex(key, r"^(pdf|note|code)-c?[1-9]\d*-[1-9]\d*-[1-9]\d*$")
                kind, number, index, offset = key.split("-")
                lesson = number.replace("c", "AI大赛")
                self.assertIn(lesson, materials.LESSONS)
                filename, marker, text = row
                self.assertNotRegex(filename, r"[/\\:\r\n]")
                self.assertEqual(Path(filename).suffix, suffixes[kind])
                self.assertEqual(files.setdefault((lesson, index), filename), filename)
                if kind == "pdf":
                    self.assertEqual(marker, f"第{offset}页")
                else:
                    if kind == "code":
                        self.assertIn(Path(filename).stem, materials.LESSONS[lesson][1])
                    size = 22 if kind == "code" else 8
                    self.assertEqual((int(offset) - 1) % (size - 2), 0)
                    match = re.fullmatch(rf"第{offset}–([1-9]\d*)行", marker)
                    self.assertIsNotNone(match)
                    self.assertIn(int(match[1]), range(int(offset), int(offset) + size))
                self.assertTrue(text.strip())
                self.assertEqual(materials.redact(text), text)
                self.assertNotRegex(text, r"(?i)https?://|[\w.-]+@[\w.-]+\.[a-z]{2,}|\x60{3}|[\r\n]")

    def test_course_scope_without_source_files(self):
        """无私有材料时每门课只展示关联讲次，且每条摘要均可达并注明类型。"""
        expected = dict(self.pairs)
        seen = set()
        with patch.object(materials, "catalog", side_effect=AssertionError("不应访问原件")):
            self.assertEqual(list(cloud_materials.entries("无此课程")), [])
            for title, link in materials.LINKS.items():
                lessons = set(link["lessons"])
                records = list(cloud_materials.entries(title))
                keys = {key for key in expected if key.split("-")[1].replace("c", "AI大赛") in lessons}
                self.assertEqual(len(keys), len(records), title)
                self.assertEqual(keys, {r["id"] for r in records}, title)
                for record in records:
                    key = record["id"]
                    filename, marker, text = expected[key]
                    kind = key.split("-")[0]
                    self.assertIs(record["summary_only"], True)
                    self.assertEqual(record["section"], filename)
                    self.assertEqual(record["text"], text)
                    self.assertEqual(record["marker"], f"{marker} · {cloud_materials.LABELS[kind]}")
                    seen.add(key)
        self.assertEqual(seen, expected.keys())
        self.assertEqual({k.split("-")[1].replace("c", "AI大赛") for k in seen}, materials.LESSONS.keys())

    @unittest.skipUnless((materials.FILES / "index.json").is_file(), "仅已导入配套资料的环境核对源文件")
    def test_positions_against_imported_materials(self):
        """本地验收时逐条对照 PDF 物理页或源文件行区间，云端无需这些文件。"""
        from core import evidence

        links = {"核对全部讲次": {"lessons": list(materials.LESSONS)}}
        with patch.object(materials, "LINKS", links):
            positions = {r["id"]: (Path(r["section"]).name, r["marker"])
                         for r in evidence._files("核对全部讲次") if not r.get("summary_only")}
        for key, (filename, marker, _) in self.pairs:
            with self.subTest(source=key):
                self.assertEqual(positions.get(key), (filename, marker))
