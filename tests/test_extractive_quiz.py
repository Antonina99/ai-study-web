"""按本地证据构造单选题的离线回归。无需模型、凭据或私有课程副本。"""
import json
import unittest
from unittest.mock import patch

from core import data, llm, quality
from tests import quality_benchmark


def article(text, key="guide-3", **fields):
    """最小资料片段，保留本地位置。"""
    return dict(id=key, course="示例", section="资料", marker="第 3 节", text=text, **fields)


def sample(entry, answer, choices, task="complete"):
    """构造模型只负责选句、挑选待考词和干扰项的响应。"""
    return dict(source_id=entry["id"], quote=entry["text"], answer_text=answer,
                distractors=choices, task=task)


def generate(entries, batch):
    """模拟一次模型调用，返回页面会收到的洗牌后结果。"""
    with patch.object(llm, "call_llm", return_value=json.dumps(batch, ensure_ascii=False)):
        return data.generate_practical_quiz("范围", "agent_fullstack", "mock", "mock",
                                            num_q=4, evidence=entries)


class ExtractiveQuizTests(unittest.TestCase):
    """只有能从同一引用恢复的答案才可参与判分。"""

    def test_verified_case_uses_the_complete_local_sentence(self):
        """模型截掉否定前缀和附加错误解析时，页面仍展示完整依据。"""
        entry = article("请注意。该示例不要求公开部署远程服务。后文。")
        raw = sample(entry, "远程服务", ["检索插件", "存储引擎", "缓存实例"], "verify")
        raw.update(quote="要求公开部署远程服务", q="虚构的题干",
                   analysis={"wrong_reasons": "虚构的必要条件"}, marker="999")
        q, = generate([entry], [raw])
        expected = "该示例不要求公开部署远程服务。"
        self.assertEqual(q["options"][q["answer"]], expected)
        self.assertEqual(q["citations"], [{**entry, "quote": expected}])
        self.assertEqual([v for v in q["options"] if v in entry["text"]], [expected])
        self.assertIn(expected, q["analysis"]["correct_reason"])
        self.assertNotIn("虚构", str(q))

    def test_code_argument_and_shuffle_do_not_corrupt_the_quote(self):
        """按代码行取证时保留大小写和原有的字母参数。"""
        line = 'items = load(A, B, pattern="*.txt")'
        entry = article("init()\n" + line + "\nreturn items", "code-1-3-21")
        raw = sample(entry, "*.txt", ["*.md", "**/*.txt", "*.pdf"])
        raw["quote"] = 'pattern="*.txt"'
        with patch.object(data.random, "shuffle", side_effect=lambda opts: opts.reverse()):
            q, = generate([entry], raw)
        self.assertEqual(q["answer"], 3)
        self.assertIn(line.replace("*.txt", "____"), q["q"])
        self.assertIn(line, q["analysis"]["correct_reason"])
        self.assertEqual(q["citations"][0]["quote"], line)

    def test_summary_is_not_represented_as_a_transcript(self):
        """只有摘要可用时，题目仍要标清依据范围。"""
        entry = article("示例中对商品价格执行结构化查询。", "pdf-1-1-15", summary_only=True)
        q, = generate([entry], sample(entry, "结构化查询", ["文档切分", "图像生成", "文本补全"]))
        for value in (q["q"], q["citation_status"], q["explain"]):
            self.assertIn("来源摘要", value)
            self.assertNotIn("原文", value)
        self.assertTrue(q["citations"][0]["summary_only"])

    def test_conflicting_distractor_in_other_material_is_rejected(self):
        """候选范围内能找到第二个资料原句时，禁止给出唯一判分。"""
        one = article("此处的检索示例调用了向量数据库。")
        two = article("此处的检索示例调用了商品数据库。", "note-3-2-1")
        raw = sample(one, "向量数据库", ["商品数据库", "缓存数据库", "业务数据库"])
        self.assertEqual(len(generate([one], raw)), 1)
        self.assertEqual(generate([one, two], raw), [])
        row, = quality_benchmark.quiz_checks(json.dumps(raw), [one, two])
        self.assertTrue(row["quotes_match"])
        self.assertTrue(row["issue"])

    def test_false_terms_aliases_and_incomplete_readouts_fail_closed(self):
        """不能从完整标识符、负号、小数中截取一部分充当答案。"""
        for text, key, choices in [
                ("服务端用 FastMCP 注册工具。", "MCP", ["TCP", "SSE", "REST"]),
                ("服务端用 FastMCP 注册工具。", "SSE", ["TCP", "MCP", "REST"]),
                ("此处的设备样例温度为 -12 度。", "12", ["13", "14", "15"]),
                ("实测平均耗时为 35.5 毫秒。", "35", ["36", "38", "40"]),
                ("实际使用的批处理大小为 16。", "16", ["16.0", "32", "64"]),
                ("使用了递归检索执行查询。", "递归检索", ["递 归 检 索", "缓存", "索引"]),
                ("训练过程中为何缓存这些内容？", "缓存", ["保存", "复制", "整理"]),
                ("服务端用 FastMCP 注册工具。", "FastMCP", ["MCP", "ＳＳＥ", "sse"])]:
            with self.subTest(text=text, key=key):
                entry = article(text)
                self.assertEqual(generate([entry], sample(entry, key, choices)), [])

    def test_batch_validation_and_replay_are_consistent(self):
        """同一考点换题型不重复发放，错误编号和两套判分数据均不能通过。"""
        entry = article("该课通过稠密向量表示文档内容。")
        raw = sample(entry, "稠密向量", ["稀疏向量", "哈希表", "分词树"])
        batch = [{**raw, "answer": 2}, {**raw, "source_id": "guide-999"},
                 {**raw, "distractors": ["a", "b", {}]}, raw, {**raw, "task": "verify"}]
        got = generate([entry], batch)
        kept = []
        rows = quality_benchmark.quiz_checks(json.dumps(batch), [entry], kept)
        self.assertEqual([bool(r["issue"]) for r in rows], [True, True, True, False, True])
        self.assertEqual(len(got), 1)
        self.assertEqual(len(kept), 1)
        self.assertEqual(quality.quiz_signature(got[0]), quality.quiz_signature(kept[0]))

    def test_supplement_skips_exact_ai_duplicate(self):
        """自动补题时，优先选择另一句导读，避免与已选 AI 题重复。"""
        first = "这个示例使用向量检索找到和问题语义相近的文档。"
        second = "该示例使用前缀缓存降低重复输入带来的预填充开销。"
        entry = article(first)
        ai, = generate([entry], sample(entry, "向量检索", ["语音合成", "模型训练", "脚本执行"]))
        section = {"title": "示例", "body": first + second}
        course = {"summary": {"sections": [section],
                              "keywords": ["向量检索", "前缀缓存", "服务器", "哈希表", "订单", "数据库"]}}
        with patch.object(data, "KB", {"courses": {"示例": course}}):
            results = data.supplement_questions([ai], "示例", section, 2)
        self.assertEqual([q["citations"][0]["quote"] for q in results], [first, second])
