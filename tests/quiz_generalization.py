"""自动出题跨课程评估。只准备输入与回放，所有真实生成都在测试脚本之外。"""
import argparse
from contextlib import contextmanager
import json
from pathlib import Path
from unittest.mock import patch

from tests import quality_benchmark, quiz_benchmark as bench

# 先固定章节，再查看模型答卷。保留第三门课的全部样本用于最后一次验收。
PAIRED = [
    ("1-0", 9, "ai_pm_architect"), ("1-0", 13, "prompt_coding"),
    ("1-0", 20, "llm_algorithm"), ("3-6", 4, "agent_fullstack"),
    ("3-6", 8, "agent_fullstack"), ("3-6", 21, "prompt_coding"),
]
HOLDOUT = [
    ("1-0", 12, "ai_pm_architect"), ("1-0", 17, "ai_pm_architect"),
    ("3-6", 16, "agent_fullstack"), ("3-6", 24, "infra_devops"),
    ("3-10", 1, "infra_devops"), ("3-10", 6, "llm_algorithm"),
    ("3-10", 12, "prompt_coding"), ("3-10", 18, "agent_fullstack"),
]
BATCHES = {"baseline": PAIRED, "optimized": PAIRED, "holdout": HOLDOUT}
BASE = bench.BASE.parent / "quiz_v3"
RATINGS = Path(__file__).with_name("quiz_generalization_ratings.json")


@contextmanager
def suite():
    """验证历史隔离和留出集边界，复用上一轮的评测流程，避免混用答卷。"""
    previous = {k for k, _, _ in quality_benchmark.QUIZZES + bench.PAIRED + bench.HOLDOUT}
    current = PAIRED + HOLDOUT
    if previous.intersection(k for k, _, _ in current):
        raise ValueError("课程已经参与历史出题评测")
    if len({(k, n) for k, n, _ in current}) != len(current):
        raise ValueError("评测章节重复")
    with patch.multiple(bench, BASE=BASE, RATINGS=RATINGS, BATCHES=BATCHES):
        yield


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("batch", choices=BATCHES)
    parser.add_argument("--score", action="store_true", help="按固定答卷离线评分")
    args = parser.parse_args()
    with suite():
        if args.score:
            print(json.dumps(bench.score(args.batch), ensure_ascii=False, indent=2))
        else:
            bench.prepare(args.batch)
