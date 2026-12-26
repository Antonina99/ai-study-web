"""可随应用分发的课程向量索引与 CPU 重排器，不联网、不依赖本地模型进程。"""
from functools import lru_cache
import hashlib
import math
from pathlib import Path
import re
from threading import Lock

import numpy as np


INDEX = Path(__file__).resolve().parents[1] / "assets" / "course_index.npz"
DIMS = 512
FEATURES = 10


def digest(value: str) -> str:
    """只通过内容摘要查表，课程更新后旧向量不会对应新文本。"""
    return hashlib.sha256(value.encode("utf8")).hexdigest()


def normalize(vectors):
    """按行归一化，避免零向量造成除零。"""
    return vectors / np.maximum(1e-8, np.linalg.norm(vectors, axis=-1, keepdims=True))


@lru_cache(maxsize=8192)
def tokens(text: str) -> frozenset:
    """分离英文、数字标识符与中文二元词，忽略对检索无益的通用词。"""
    from core.retrieval import _terms
    return frozenset(_terms(text)).difference({"哪种", "根据", "课件", "导读", "笔记", "原文", "课堂", "资料"})


def features(query: str, documents: list[str], semantic, idf) -> np.ndarray:
    """计算同一对问题和片段的相关性、稀有词、数字、短语和局部覆盖特征。"""
    terms = tokens(query)
    weights = {t: idf(t) for t in terms}
    total = sum(weights.values()) or 1
    ids = {t for t in terms if t.isascii()}
    numbers = {t for t in ids if t.isdigit()}
    phrases = set(re.findall(r"[a-z0-9_.+-]{3,}", query.casefold()))
    rows = []
    for doc, cosine in zip(documents, semantic):
        found = tokens(doc).intersection(terms)
        lower = doc.casefold()
        windows = [lower[i:i+96] for i in range(0, len(lower), 64)]
        local = max((sum(weights[w] for w in found if w in part) for part in windows), default=0)
        rows.append([cosine, len(found) / max(1, len(terms)), sum(weights[t] for t in found) / total,
                     len(ids & found) / max(1, len(ids)), len(numbers & found) / max(1, len(numbers)),
                     sum(p in lower for p in phrases) / max(1, len(phrases)), local / total,
                     math.log1p(len(found)), math.log1p(len(doc)), math.log1p(len(query))])
    return np.asarray(rows, dtype=np.float32)


class CourseIndex:
    """哈希定位文档向量，查询使用课程词向量加权池化，候选按蒸馏模型重排。"""

    def __init__(self, path: Path):
        """仅加载无可执行对象的定型数据。"""
        with np.load(path, allow_pickle=False) as archive:
            if int(archive["format"].item()) != 1:
                raise ValueError("课程索引格式不匹配")
            self.docs = {k: i for i, k in enumerate(archive["docs"].tolist())}
            self.terms = {k: i for i, k in enumerate(archive["terms"].tolist())}
            self.matrix = normalize(archive["matrix"].astype(np.float32))
            self.vectors = normalize(archive["vectors"].astype(np.float32))
            self.weights = archive["idf"]
            self.params = [archive[k] for k in ("mean", "std", "w1", "b1", "w2", "b2")]
        if (self.matrix.shape != (len(self.docs), DIMS) or self.vectors.shape != (len(self.terms), DIMS)
                or self.weights.shape != (len(self.terms),) or not self.terms or not self.docs
                or any(not np.isfinite(x).all() for x in [*self.params, self.weights, self.matrix, self.vectors])
                or np.any(self.params[1] <= 0)):
            raise ValueError("课程向量数据异常")
        self.predict(np.zeros((1, FEATURES), dtype=np.float32))

    def idf(self, word: str) -> float:
        """返回发布语料上的平滑逆文档频率。"""
        i = self.terms.get(digest(word))
        return float(self.weights[i]) if i is not None else 1.0

    def embed(self, text: str) -> np.ndarray:
        """将新问题或新增文本投影到课堂语义空间。"""
        indices = [self.terms.get(digest(t)) for t in sorted(tokens(text))]
        indices = [i for i in indices if i is not None]
        if not indices:
            return np.zeros(DIMS, np.float32)
        return normalize(np.sum(self.vectors[indices] * self.weights[indices, None], axis=0))

    def similarities(self, query: str, documents: list[str]) -> np.ndarray:
        """只对上游已经限定来源和章节的片段做余弦评分。"""
        vector = self.embed(query)
        scores = []
        for document in documents:
            i = self.docs.get(digest(document))
            doc = self.matrix[i] if i is not None else self.embed(document)
            scores.append(float(doc @ vector))
        return np.array(scores, dtype=np.float32)

    def predict(self, batch: np.ndarray) -> np.ndarray:
        """应用蒸馏得到的两层神经网络，输出每个候选的相关性分数。"""
        mean, std, w1, b1, w2, b2 = self.params
        hidden = np.tanh(((batch - mean) / std).clip(-5, 5) @ w1 + b1)
        return (hidden @ w2 + b2).reshape(len(batch))


class PortableModels:
    """跨会话只读共享。启动失败时保留 BM25 和字符向量检索。"""
    def __init__(self, path: Path = INDEX):
        """保持冷启动轻量，仅首次检索时访问索引文件。"""
        self.path = path
        self.lock = Lock()
        self.index = None
        self.stamp = None

    def scores(self, op: str, query: str, documents: list[str], timeout=90):
        """返回与现有 BGE 工作进程相同接口的浮点列表。"""
        if not documents:
            return None
        try:
            stamp = self.path.stat().st_mtime_ns
            with self.lock:
                if stamp != self.stamp:
                    self.stamp, self.index = stamp, None
                    self.index = CourseIndex(self.path)
                index = self.index
            if not index:
                return None
            values = index.similarities(query, documents)
            if op == "rerank":
                values = index.predict(features(query, documents, values, index.idf))
            if values.shape == (len(documents),) and np.isfinite(values).all():
                return values.tolist()
        except Exception:
            return None
        return None
