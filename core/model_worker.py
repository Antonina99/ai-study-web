"""隔离运行本地 BGE 推理。只通过标准输入输出传 JSON，不联网，不执行课件代码。"""
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile

os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", TOKENIZERS_PARALLELISM="false")

import numpy as np
import torch
from transformers import AutoModel, AutoModelForSequenceClassification, AutoTokenizer


ROOT = Path(__file__).resolve().parents[1] / "assets" / "retrieval"
VECTOR_DIR = ROOT / "bge-small-zh-v1.5"
RANK_DIR = ROOT / "bge-reranker-base"
DEVICE = "cuda" if torch.cuda.is_available() else "cpu"
torch.set_num_threads(min(4, torch.get_num_threads()))


def _load(path, cls):
    """只允许本地配置、快速分词器与 safetensors 权重。"""
    tokenizer = AutoTokenizer.from_pretrained(path, local_files_only=True, trust_remote_code=False)
    model = cls.from_pretrained(path, local_files_only=True, trust_remote_code=False,
                                use_safetensors=True)
    if DEVICE == "cuda":
        model.half()
    return tokenizer, model.eval().to(DEVICE)


def _index_path():
    """缓存版本包含编码策略、权重、配置与分词器内容。"""
    digest = hashlib.sha256(b"bge-zh-cls-512-overlap48-mean-v1")
    for path in sorted(VECTOR_DIR.iterdir()):
        if path.suffix in (".json", ".safetensors", ".txt"):
            digest.update(path.read_bytes())
    return ROOT / f"vectors-{digest.hexdigest()[:24]}.npz"


class Encoder:
    """缓存文档向量，查询只在当前请求内编码。"""

    def __init__(self):
        """创建编码器并恢复可复用的文档缓存。"""
        self.tokenizer, self.model = _load(VECTOR_DIR, AutoModel)
        self.file = _index_path()
        self.cache = {}
        try:
            with np.load(self.file, allow_pickle=False) as saved:
                keys, vectors = saved["keys"], saved["vectors"]
                if (vectors.shape == (len(keys), self.model.config.hidden_size)
                        and np.isfinite(vectors).all()):
                    self.cache = dict(zip(keys.tolist(), vectors))
        except Exception:
            # 缓存损坏或旧格式不可用，仍可从当前资料重建。
            self.cache = {}

    def save(self):
        """原子写入，磁盘只持久化摘要和向量。"""
        try:
            with tempfile.NamedTemporaryFile(dir=ROOT, suffix=".tmp", delete=False) as f:
                np.savez(f, keys=list(self.cache), vectors=np.stack(list(self.cache.values())))
            os.replace(f.name, self.file)
        except OSError:
            return

    def encode(self, texts):
        """对长段落的重叠窗口聚合 CLS，再按文档归一化。"""
        batches = self.tokenizer(texts, truncation=True, max_length=512, stride=48,
                                 return_overflowing_tokens=True, padding=True, return_tensors="pt")
        mapping = batches.pop("overflow_to_sample_mapping")
        encoded = self.model(**batches.to(DEVICE)).last_hidden_state[:, 0].float().cpu()
        combined = torch.zeros((len(texts), encoded.shape[1]))
        combined.index_add_(0, mapping, encoded)
        return torch.nn.functional.normalize(combined, dim=1).numpy()

    def scores(self, query, documents):
        """仅对本次范围内文档计算余弦相似度，按输入顺序返回。"""
        keys = [hashlib.sha256(doc.encode("utf8")).hexdigest() for doc in documents]
        missing = {key: doc for key, doc in zip(keys, documents) if key not in self.cache}
        order = sorted(missing, key=lambda key: len(missing[key]))
        size = 32 if DEVICE == "cuda" else 8
        for start in range(0, len(order), size):
            batch = order[start:start + size]
            vectors = self.encode([missing[k] for k in batch])
            self.cache.update(zip(batch, vectors))
        if missing:
            self.save()
        vector = self.encode(["为这个句子生成表示以用于检索相关文章：" + query])[0]
        return (np.stack([self.cache[key] for key in keys]) @ vector).tolist()


class Reranker:
    """交叉编码问题与候选片段，独立于向量召回打分。"""

    def __init__(self):
        """加载单输出打分模型。"""
        self.tokenizer, self.model = _load(RANK_DIR, AutoModelForSequenceClassification)

    def scores(self, query, documents):
        """只对候选集分批推理，返回原始 logit。"""
        result = []
        for start in range(0, len(documents), 8):
            parts = documents[start:start + 8]
            inputs = self.tokenizer([query] * len(parts), parts, padding=True, truncation=True,
                                    max_length=512, return_tensors="pt")
            result.extend(self.model(**inputs.to(DEVICE)).logits.float().flatten().tolist())
        return result


@torch.inference_mode()
def serve():
    """两个模型独立加载，失败时不回传异常中的课程内容。"""
    models = {}
    for line in sys.stdin:
        try:
            request = json.loads(line)
            op = request["op"]
            if op not in models:
                models[op] = {"vector": Encoder, "rerank": Reranker}[op]()
            scores = models[op].scores(request["query"], request["documents"])
            reply = json.dumps({"scores": scores, "device": DEVICE}, allow_nan=False)
        except Exception as error:
            reply = json.dumps({"error": type(error).__name__})
        print(reply, flush=True)


if __name__ == "__main__":
    serve()
