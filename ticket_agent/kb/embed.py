"""Embedding 抽象层.

`Embedder` 协议下两个实现：
- `SentenceTransformerEmbedder`：本地 all-MiniLM-L6-v2（384 维），无需任何 API key，
  懒加载模型（首次调用才 import torch / 下载权重），生产/demo 默认用它。
- `FakeEmbedder`：确定性 hash → 固定维向量，给离线测试用（零依赖、零下载、可复现）。

抽象的意义：检索逻辑（chunk/store/retrieve）可以脱离重型 ML 依赖单测。
"""

from __future__ import annotations

import hashlib
from typing import Protocol

import numpy as np

from ticket_agent.config import load_settings


class Embedder(Protocol):
    """文本 → 向量。"""
    @property
    def dim(self) -> int: ...

    def embed(self, texts: list[str]) -> list[list[float]]: ...


class SentenceTransformerEmbedder:
    """本地 sentence-transformers 实现（懒加载）。"""

    def __init__(self, model_name: str | None = None):
        cfg = load_settings()["embedding"]
        self._model_name = model_name or cfg["model"]
        self._dim = cfg["dim"]
        self._model = None  # 懒加载

    def _ensure_model(self):
        # 首次用到才 import，避免无谓地把 torch 拉进进程
        if self._model is None:
            from sentence_transformers import SentenceTransformer
            self._model = SentenceTransformer(self._model_name)
            self._dim = self._model.get_sentence_embedding_dimension()
        return self._model

    @property
    def dim(self) -> int:
        return self._dim

    def embed(self, texts: list[str]) -> list[list[float]]:
        model = self._ensure_model()
        vecs = model.encode(texts, normalize_embeddings=True)
        return [v.tolist() for v in np.asarray(vecs, dtype=np.float32)]


class FakeEmbedder:
    """确定性 hash embedding，仅供离线测试。

    同样文本 → 同样向量；词重合度高的文本向量更接近，足够让 top-k 排序在测试里可断言。
    """

    def __init__(self, dim: int = 64):
        self._dim = dim

    @property
    def dim(self) -> int:
        return self._dim

    def embed(self, texts: list[str]) -> list[list[float]]:
        out: list[list[float]] = []
        for text in texts:
            vec = np.zeros(self._dim, dtype=np.float32)
            # 词袋哈希：每个词散列到一个维度上加权，做出粗糙但确定的语义近似
            for word in text.lower().split():
                h = int(hashlib.md5(word.encode("utf-8")).hexdigest(), 16)
                vec[h % self._dim] += 1.0
            norm = float(np.linalg.norm(vec))
            if norm > 0:
                vec = vec / norm
            out.append(vec.tolist())
        return out


def get_embedder() -> Embedder:
    """默认 embedder（生产/demo 用本地 sentence-transformers）。"""
    return SentenceTransformerEmbedder()
