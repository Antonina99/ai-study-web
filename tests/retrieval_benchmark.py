"""用固定的 20 个课程问题对照升级前的检索结果，另测两组各 8 个问题。

项目根目录执行 python -m tests.retrieval_benchmark。需要同一批本地课程及配套资料。
只测目标出处是否出现在前 K 项。首个命中位置从 1 开始，0 表示未命中。
"""

import json
from pathlib import Path

from core import data


# 课程 ID、用户问题、预先选定的证据 ID / ID 前缀 / 文件名。
CASES = (
    ("1-2", "为什么不能把所有资料一次性放进提示词？", "guide-3"),
    ("1-2", "切分文档时怎么让相邻两段保留一部分相同文字？", "pdf-6-1-57"),
    ("1-2", "课件里 RAG 能缓解模型胡编和知识过期吗？", "pdf-5-1-5"),
    ("1-2", "企业知识库哪段代码把 BM25 和向量检索结合起来？", "code-8-4-"),
    ("3-1", "Function Calling 和 MCP 的分工是什么？", "guide-3"),
    ("3-1", "MCP 的客户端和服务端各做什么？", "pdf-10-1-30"),
    ("3-1", "MCP 除了工具还提供哪些能力？", "pdf-10-1-31"),
    ("4-8", "服务首个 token 特别慢，怎么定位 TTFT 过高的问题？", "pdf-30-1-101"),
    ("4-8", "PagedAttention 和前缀缓存分别解决什么问题？", "guide-14"),
    ("2-7", "什么时候用 LangGraph 编排图，而不是普通 LangChain 链？", "guide-10"),
    ("3-4", "OpenEvals 怎么检查回答是不是有上下文支持？", "pdf-12-1-55"),
    ("3-8", "知识蒸馏为什么不仅仅是压缩模型？", "pdf-25-1-4"),
    ("3-5", "课堂笔记里短期记忆和长期记忆是怎么区分的？", "note-17-2-121"),
    ("1-2", "课堂上 BM25 的笔记里写了什么？", "note-7-2-"),
    ("4-8", "怎么用并发压测的 Python 代码测推理性能？", "4-并发压测.py"),
    ("3-1", "门票助手怎样用 Python 声明工具？", "assistant_ticket_bot-3.py"),
    ("1-2", "原文里老师怎么用1000条数学向量解释相似度比较？", "original-49"),
    ("3-5", "老师原话里长期记忆有上限吗？", "original-285"),
    ("4-8", "原文里讲百万日活的案例时提到前缀缓存了吗？", "original-203"),
    ("3-5", "老师在原文中如何解释短期记忆？", "original-330"),
)

# 升级前的关键词检索，沿用当时按来源分组的展示顺序。
BASELINE = (0, 0, 0, 0, 0, 0, 7, 8, 6, 5, 8, 8, 9, 9, 11, 11, 1, 1, 2, 1)

# 第二组样本已参与本轮调优，不能继续作为独立验证集。
CHECKS = (
    ("3-1", "调试 MCP 时 Inspector 有什么功能？", "pdf-10-1-62"),
    ("4-8", "RadixAttention 用前缀树做什么？", "pdf-31-1-34"),
    ("4-3", "课堂笔记里 MinerU 会输出哪些格式？", "note-26-1-319"),
    ("4-3", "视频向量是按整个视频还是抽帧算的，笔记怎么说？", "note-6-3-85"),
    ("3-8", "哪份脚本可以统计微调语料的重复率？", "data_quality_report.py"),
    ("2-7", "Vanna 有哪些特点？", "pdf-37-1-37"),
    ("1-2", "酒店推荐里余弦相似度是怎么算的？", "pdf-4-1-5"),
    ("1-3", "哪份代码给客户端写了测试？", "test_client.py"),
)


def first_rank(entries: list[dict], target: str) -> int:
    """按基线相同的匹配规则查找首条目标证据。"""
    for rank, entry in enumerate(entries, 1):
        source_id = entry["id"]
        match = source_id.startswith(target) if target.endswith("-") else source_id == target
        if match or target in entry["section"]:
            return rank
    return 0


def main() -> None:
    """运行当前证据检索并输出逐题位置和两组 Top-K 命中率。"""
    items = {item["id"]: item for item in data.COURSE_INDEX}
    ranks = []
    print("序号  旧版  当前  课程  目标出处  问题")
    methods = set()
    for index, case in enumerate(CASES + CHECKS, 1):
        key, query, target = case
        entries = data.learning_evidence(items[key], query)
        methods.update(e.get("retrieval", "未标注") for e in entries)
        rank = first_rank(entries, target)
        old = BASELINE[index-1] if index <= len(BASELINE) else "-"
        ranks.append(rank)
        print(f"{index:02}    {old:2}    {rank:2}   {key}   {target}  {query}", flush=True)
    print("实际使用", sorted(methods))
    for k in (5, 12):
        for label, values in (("旧版", BASELINE), ("当前", ranks[:len(CASES)]),
                              ("额外核查", ranks[len(CASES):])):
            hits = sum(0 < rank <= k for rank in values)
            print(f"{label} Top {k}  {hits}/{len(values)}  {hits / len(values):.1%}")
    holdout = json.loads(Path(__file__).with_name("retrieval_holdout.json").read_text("utf8"))
    positions = []
    for sample in holdout:
        entries = data.learning_evidence(items[sample["course_id"]], sample["query"])
        rank = next((i for i, entry in enumerate(entries, 1)
                     if entry["id"] in sample["references"]), 0)
        positions.append(rank)
        print("独立核查", rank, sample["query"], sample["references"], flush=True)
    for k in (5, 12):
        print(f"独立核查 Top {k}  {sum(0 < p <= k for p in positions)}/{len(positions)}")


if __name__ == "__main__":
    main()
