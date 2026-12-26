"""从已发布的课程和摘要离线生成轻量索引。只在配有本地 BGE 的构建机运行。"""
from collections import Counter
import math
import os
import random
import tempfile

import numpy as np

from core import cloud_materials, data, evidence, local_models, materials, portable, retrieval


def corpus():
    """不读私有配套资料。每门课收集去重文本和本章标题，标题用于排序蒸馏。"""
    groups = []
    for title in sorted(materials.LINKS):
        course = data.KB["courses"].get(title)
        if not course:
            continue
        entries = [*evidence.originals(course, title), *evidence.guides(course, title),
                   *cloud_materials.entries(title)]
        docs = list(dict.fromkeys(evidence.passage(e) for e in entries if e["id"] != "guide-0-2"))
        queries = [s["title"] for s in data.course_sections(course) if s.get("title")]
        groups.append((docs, queries))
    return groups


def encode(texts):
    """利用已有离线向量缓存，只导出清单中的项。"""
    worker = local_models.MODELS
    if not worker.scores("vector", "课程", texts, timeout=900):
        raise RuntimeError("需要完整 BGE 向量模型")
    keys = [portable.digest(t) for t in texts]
    for path in sorted(local_models.ROOT.glob("vectors-*.npz"), key=lambda p: -p.stat().st_mtime):
        with np.load(path, allow_pickle=False) as saved:
            offsets = {k: i for i, k in enumerate(saved["keys"].tolist())}
            if all(k in offsets for k in keys):
                return saved["vectors"][[offsets[k] for k in keys]]
    raise RuntimeError("向量缓存与语料不匹配")


def vector_assets(groups):
    """融合术语本身的 BGE 表示与出现它的课程片段中心，按维度保存量化结果。"""
    docs = list(dict.fromkeys(d for group, _ in groups for d in group))
    terms = Counter(t for doc in docs for t in portable.tokens(doc))
    words = sorted(w for w, count in terms.items() if count >= 2 or w.isascii() and len(w) <= 32)
    print("公开片段与词数", len(docs), len(words), flush=True)
    vectors = encode(docs + words)
    doc, term = vectors[:len(docs)], vectors[len(docs):]
    center = doc.mean(axis=0)
    doc = portable.normalize(doc - center)
    term = portable.normalize(term - term.mean(axis=0))
    positions = {word: i for i, word in enumerate(words)}
    sums = np.zeros_like(term)
    for text, value in zip(docs, doc):
        indices = [positions[t] for t in portable.tokens(text) if t in positions]
        if indices:
            sums[indices] += value
    term = portable.normalize(0.65 * term + 0.75 * portable.normalize(sums))
    idf = [math.log(1 + len(docs) / terms[t]) for t in words]
    return dict(format=1, docs=[portable.digest(d) for d in docs], terms=[portable.digest(w) for w in words],
                matrix=quantize(doc), vectors=quantize(term), idf=np.array(idf, np.float32))


def quantize(rows):
    """每个归一化向量独立量化，加载时再次归一化即可还原方向。"""
    return np.rint(rows * (127 / np.maximum(1e-8, np.abs(rows).max(axis=1, keepdims=True)))).astype('int8')


def training_data(groups, index):
    """每个导读标题采样词法、语义及随机候选。教师只使用本地重排模型。"""
    rng = random.Random(19)
    x, y = [], []
    for docs, queries in groups:
        for query in queries:
            lexical = retrieval.bm25(query, docs)
            semantic = index.similarities(query, docs)
            order = [*np.argsort(lexical)[-5:], *np.argsort(semantic)[-5:],
                     *rng.sample(range(len(docs)), min(4, len(docs)))]
            chosen = list(dict.fromkeys(order))[:12]
            candidates = [docs[i] for i in chosen]
            scores = local_models.MODELS.scores("rerank", query, candidates)
            if scores is None:
                raise RuntimeError("需要完整 BGE 重排模型")
            x.extend(portable.features(query, candidates, semantic[chosen], index.idf))
            y.extend(scores)
        print("已取得重排训练对", len(y), flush=True)
    return np.stack(x), np.asarray(y, np.float32).reshape(-1, 1)


def fit(x, y):
    """标准化特征并以教师相关性为目标，训练一层隐层的回归网络。"""
    mean, std = x.mean(axis=0), x.std(axis=0).clip(0.05, None)
    x = ((x - mean) / std).clip(-5, 5)
    rng = np.random.default_rng(19)
    w1 = rng.normal(0, 0.16, (x.shape[1], 24)).astype(np.float32)
    w2 = rng.normal(0, 0.16, (24, 1)).astype(np.float32)
    b1, b2 = np.zeros(24, np.float32), np.array([y.mean()], np.float32)
    for _ in range(45):
        for batch in np.array_split(rng.permutation(len(x)), max(1, len(x) // 96)):
            xi = x[batch]
            h = np.tanh(xi @ w1 + b1)
            err = (h @ w2 + b2 - y[batch]) * (0.012 / len(batch))
            delta = (err @ w2.T) * (1 - h * h)
            w2 -= h.T @ err
            b2 -= err.sum(axis=0)
            w1 -= xi.T @ delta
            b1 -= delta.sum(axis=0)
    return dict(mean=mean, std=std, w1=w1, b1=b1, w2=w2, b2=b2)


def main():
    """新模型完成训练并回读通过后才替换发布文件。"""
    groups = corpus()
    assets = vector_assets(groups)
    with tempfile.TemporaryDirectory(dir=portable.INDEX.parent) as directory:
        path = portable.INDEX.parent / directory / "staging.npz"
        seed = np.zeros((1, portable.FEATURES), np.float32)
        np.savez(path, **assets, **fit(seed, seed[:, :1]))
        index = portable.CourseIndex(path)
        x, y = training_data(groups, index)
        np.savez_compressed(path, **assets, **fit(x, y))
        verified = portable.CourseIndex(path)
        if not np.isfinite(verified.predict(x)).all():
            raise ValueError("模型参数无效")
        os.replace(path, portable.INDEX)
        print("已生成 CPU 索引", len(verified.docs), len(verified.terms), len(y))


if __name__ == "__main__":
    main()
