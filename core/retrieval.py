"""按课程范围召回 BM25 与 BGE 候选，用 RRF 融合，再做交叉编码重排。"""
from collections import Counter
from functools import lru_cache
from math import log1p, sqrt
import re
import unicodedata

from core import evidence, local_models, portable


def select_models():
    """有完整本机权重时选用原工作进程，普通部署使用随版本发布的轻量模型。"""
    if all((local_models.ROOT / folder / "model.safetensors").is_file()
           for folder in local_models.FOLDERS.values()):
        return local_models.MODELS
    return portable.PortableModels()


MODELS = select_models()


STOP = frozenset("什么 怎么 如何 一个 哪些 课程 当前 内容 老师 一下 这个 可以 总结".split())
INTENT = {
    "code": r"代码|源码|脚本|\.py\b|python|函数实现",
    "original": r"原文|原话|逐字稿|转写",
    "pdf": r"课件|幻灯片|pdf|ppt",
    "note": r"笔记|课堂问答",
    "guide": r"导读|复核",
}
LIMITS = {"original": 4, "guide": 2, "pdf": 2, "note": 2, "code": 2}


@lru_cache(maxsize=4096)
def _terms(text: str) -> Counter:
    """中文采用重叠二元词，英文保留专业名、数字与复合标识符的组成部分。"""
    text = unicodedata.normalize("NFKC", text)
    text = text.casefold()
    terms = Counter()
    for word in re.findall(r"[a-z0-9]+|[\u4e00-\u9fff]+", text):
        if word.isascii():
            terms[word] += 1
        else:
            terms.update(word[i:i+2] for i in range(len(word)-1) if word[i:i+2] not in STOP)
    return terms


def bm25(query: str, documents: list[str], k1=1.5, b=0.75) -> list[float]:
    """按当前文档集合计算正 IDF、文档长度归一化和词频饱和分数。"""
    terms = set(_terms(query))
    docs = [_terms(text) for text in documents]
    lengths = [sum(doc.values()) for doc in docs]
    n = len(docs)
    avg = sum(lengths) / max(1, n) or 1
    df = Counter(t for doc in docs for t in terms.intersection(doc))
    weights = {t: log1p((n - freq + 0.5) / (freq + 0.5)) for t, freq in df.items()}
    scores = []
    for doc, length in zip(docs, lengths):
        norm = k1 * (1 - b + b * length / avg)
        scores.append(sum(weights[t] * (k1 + 1) * doc[t] / (doc[t] + norm)
                          for t in terms.intersection(doc)))
    return scores


def _char_cosine(query: str, documents: list[str]) -> list[float]:
    """没有神经模型时，字符二元组稀疏向量仍能匹配中文和标识符片段。"""
    def vector(text):
        chars = re.sub(r"[\W_]", "", text.casefold())
        return Counter(zip(chars, chars[1:]))

    target = vector(query)
    norm = sqrt(sum(x * x for x in target.values()))
    scores = []
    for text in documents:
        doc = vector(text)
        denom = norm * sqrt(sum(x * x for x in doc.values()))
        scores.append(sum(doc[t] * v for t, v in target.items()) / denom if denom else 0)
    return scores


def _rank(scores, minimum):
    """保留有信号的结果和稳定的平分顺序。"""
    return sorted((i for i, s in enumerate(scores) if s > minimum), key=scores.__getitem__, reverse=True)


def _shortlist(kinds, lexical, semantic, neural, requested):
    """双路倒数排名融合，各来源保留少量独立候选，避免长文或单一来源占满。"""
    fused = Counter()
    reserve = set()
    for ranking in (_rank(lexical, 0), _rank(semantic, 0.3 if neural else 0.04)):
        counts = Counter()
        for rank, i in enumerate(ranking, 1):
            kind = kinds[i]
            counts[kind] += 1
            if counts[kind] <= (7 if kind in requested else 4) or rank <= 20:
                reserve.add(i)
            fused[i] += 1 / (30 + rank)
    shortlist = reserve | {i for i, _ in fused.most_common(24)}
    return sorted(shortlist, key=lambda i: (-fused[i], i)), fused


def _rerank(query, documents, kinds, candidates, fused, requested):
    """重排仅改变本地索引次序。模型不可用时用词语覆盖度和融合分数排序。"""
    parts = [documents[i] for i in candidates]
    logits = MODELS.scores("rerank", query, parts)
    results = {}
    terms = set(_terms(query))
    for pos, i in enumerate(candidates):
        prior = fused[i] * 15
        if logits is None:
            coverage = len(terms.intersection(_terms(documents[i]))) / max(1, len(terms))
            score = 2 * prior + 2 * coverage
        else:
            score = logits[pos] + prior
        results[i] = score + (3 if kinds[i] in requested else 0)
    return sorted(candidates, key=results.__getitem__, reverse=True), logits


def expand_query(query):
    """补充资料里常见的专业词和代码标识符，仅影响排序。"""
    aliases = []
    if "checkpoint" in query.casefold():
        aliases.append("check point 检查点")
    if "mcp" in query.lower():
        for name, term in (("工具", "Tools"), ("资源", "Resources"), ("提示模板", "Prompts")):
            if name in query:
                aliases.append(term)
    if re.search(r"切分|分块|分段|切片|文本块", query) and re.search(
            r"重叠|交叠|相同|重复|衔接|上下文连续|前后文", query):
        aliases.append("切片重叠 滑动窗口 chunk_overlap")
    if re.search(r"代码|脚本|源码|文件名|\.py\b", query):
        for word, identifier in (("客户端", "client"), ("服务端", "server"), ("测试", "test"),
                                 ("配置", "config"), ("训练", "train"), ("评估", "eval")):
            if word in query:
                aliases.append(identifier)
    return " ".join([query, *aliases])


def search(entries, query, terms, overview=False):
    """只对已限定课程和章节的候选排序，逐条返回原始出处及有限长度的文本。"""
    if not entries or not query.strip():
        return []
    documents = [evidence.passage(e) for e in entries]
    kinds = [e["id"].split("-")[0] for e in entries]
    requested = {kind for kind, pat in INTENT.items() if not overview and re.search(pat, query, re.I)}
    if not overview:
        query = expand_query(query)
    lexical = bm25(query, documents)
    semantic = MODELS.scores("vector", query, documents)
    neural = semantic is not None
    if not neural:
        semantic = _char_cosine(query, documents)
    candidates, fused = _shortlist(kinds, lexical, semantic, neural, requested)
    if not candidates:
        return []
    ranked, logits = _rerank(query, documents, kinds, candidates, fused, requested)
    # 两个模型的信号都很弱时，避免把无关的最近邻当成课程答案。
    if not overview and neural and logits and max(semantic) < 0.5:
        if max(logits) < -6 or (not any(lexical) and max(logits) < -3):
            return []
    lightweight = isinstance(MODELS, portable.PortableModels)
    encoder = "BGE 课程向量" if lightweight else "BGE 向量"
    ranker = "蒸馏 Rerank" if lightweight else "BGE 重排"
    method = "BM25 + " + (encoder if neural else "字符向量")
    method += " · " + (ranker if logits is not None else "规则重排")
    counts, seen, result = Counter(), set(), []
    single_source = len(set(kinds)) == 1
    for i in ranked:
        entry, kind = entries[i], kinds[i]
        key = entry["text"].strip()
        if counts[kind] >= (5 if single_source else LIMITS[kind]) or key in seen:
            continue
        counts[kind] += 1
        seen.add(key)
        size = {"code": 1050, "original": 950}.get(kind, 700)
        result.append({**evidence.excerpt(entry, terms, size), "retrieval": method,
                       "vector_used": neural, "rerank_used": logits is not None})
    return result


def prebuild() -> None:
    """从全量已绑定课程预热本机缓存，输出条数和运行设备，不打印正文。"""
    from core import data

    if isinstance(MODELS, portable.PortableModels):
        raise SystemExit("预热完整 BGE 需要本机权重。部署版已预先构建，请运行 tests.retrieval_benchmark。")

    documents = list(dict.fromkeys(
        evidence.passage(entry)
        for item in data.COURSE_INDEX if (title := item.get("kb_name"))
        for entry in evidence.candidates(data.KB["courses"][title], title)
    ))
    if not documents:
        raise SystemExit("尚未绑定课程。")
    vectors = MODELS.scores("vector", "课程学习", documents, timeout=600)
    rerank = MODELS.scores("rerank", "课程学习", ["学习课程资料"])
    print(f"已索引 {len(vectors or [])}/{len(documents)} 条，推理设备 {MODELS.device or '不可用'}")
    if not vectors or not rerank:
        raise SystemExit("本地模型未全部就绪，应用会自动降级。请检查 docs/materials.md。")
    print("向量检索和交叉编码重排均可用。")


if __name__ == "__main__":
    prebuild()
