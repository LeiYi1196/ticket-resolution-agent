"""向量库抽象层.

`VectorStore` 协议下两个后端：
- `InMemoryStore`：numpy 矩阵 + 余弦相似度，落盘到 data/vectorstore/（npz + json），
  默认后端，测试与 quick demo 无需 Docker。
- `PgVectorStore`：真 Postgres + pgvector（`<=>` 余弦距离），生产路径，docker-compose 起。

抽象的意义（面试点）：检索逻辑可在零基础设施下单测；切到 pgvector 只是换实现，行为一致。
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Protocol

import numpy as np

from ticket_agent.config import load_settings, vector_backend
from ticket_agent.models import RetrievedChunk

ROOT = Path(__file__).resolve().parent.parent.parent


def _default_persist_dir() -> Path:
    """内存后端索引落盘目录（每次调用读环境变量，便于测试隔离到 tmp）。"""
    return Path(os.environ.get("VECTORSTORE_DIR", str(ROOT / "data" / "vectorstore")))


class VectorStore(Protocol):
    """KB 片段的向量存取。"""

    def reset(self) -> None: ...

    def add(self, metadatas: list[dict], vectors: list[list[float]]) -> None: ...

    def search(self, query_vec: list[float], k: int) -> list[RetrievedChunk]: ...


# ── 内存后端 ────────────────────────────────────────────

class InMemoryStore:
    """numpy 余弦相似度，落盘以便跨进程（CLI ingest → uvicorn 查询）复用。"""

    def __init__(self, persist_dir: Path | None = None):
        self._dir = persist_dir or _default_persist_dir()
        self._vectors: np.ndarray | None = None     # (N, dim)，已 L2 归一化
        self._meta: list[dict] = []                 # 与行对齐：{doc_id, chunk_id, text}

    def reset(self) -> None:
        self._vectors = None
        self._meta = []

    def add(self, metadatas: list[dict], vectors: list[list[float]]) -> None:
        if not metadatas:
            return
        mat = _normalize(np.asarray(vectors, dtype=np.float32))
        self._vectors = mat if self._vectors is None else np.vstack([self._vectors, mat])
        self._meta.extend(metadatas)

    def search(self, query_vec: list[float], k: int) -> list[RetrievedChunk]:
        if self._vectors is None or not self._meta:
            return []
        q = _normalize(np.asarray([query_vec], dtype=np.float32))[0]
        # 向量已归一化，点积即余弦相似度
        sims = self._vectors @ q
        top = np.argsort(-sims)[:k]
        return [
            RetrievedChunk(
                doc_id=self._meta[i]["doc_id"],
                chunk_id=self._meta[i]["chunk_id"],
                text=self._meta[i]["text"],
                score=float(sims[i]),
            )
            for i in top
        ]

    # 落盘 / 加载（内存后端跨进程复用的关键）
    def save(self) -> None:
        self._dir.mkdir(parents=True, exist_ok=True)
        if self._vectors is not None:
            np.savez(self._dir / "index.npz", vectors=self._vectors)
        (self._dir / "meta.json").write_text(
            json.dumps(self._meta, ensure_ascii=False), encoding="utf-8"
        )

    def load(self) -> "InMemoryStore":
        idx, meta = self._dir / "index.npz", self._dir / "meta.json"
        if idx.exists() and meta.exists():
            self._vectors = np.load(idx)["vectors"]
            self._meta = json.loads(meta.read_text(encoding="utf-8"))
        return self


def _normalize(mat: np.ndarray) -> np.ndarray:
    """逐行 L2 归一化（零向量保持为零）。"""
    norms = np.linalg.norm(mat, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    return mat / norms


# ── pgvector 后端 ────────────────────────────────────────

class PgVectorStore:
    """Postgres + pgvector。需要 DATABASE_URL 与 docker-compose 起的实例。"""

    def __init__(self, dim: int, dsn: str | None = None, table: str | None = None):
        self._dim = dim
        self._dsn = dsn or os.environ.get("DATABASE_URL")
        if not self._dsn:
            raise RuntimeError("VECTOR_BACKEND=pgvector 需要设置 DATABASE_URL")
        self._table = table or load_settings()["vector_store"]["pg_table"]
        self._ensure_schema()

    def _connect(self):
        import psycopg  # 延迟 import：内存后端用户无需装 psycopg
        return psycopg.connect(self._dsn)

    def _ensure_schema(self) -> None:
        from pgvector.psycopg import register_vector
        with self._connect() as conn:
            conn.execute("CREATE EXTENSION IF NOT EXISTS vector")
            register_vector(conn)
            conn.execute(
                f"CREATE TABLE IF NOT EXISTS {self._table} ("
                f"  id BIGSERIAL PRIMARY KEY,"
                f"  doc_id TEXT NOT NULL,"
                f"  chunk_id TEXT NOT NULL,"
                f"  text TEXT NOT NULL,"
                f"  embedding vector({self._dim})"
                f")"
            )
            conn.commit()

    def reset(self) -> None:
        with self._connect() as conn:
            conn.execute(f"TRUNCATE {self._table}")
            conn.commit()

    def add(self, metadatas: list[dict], vectors: list[list[float]]) -> None:
        from pgvector.psycopg import register_vector
        with self._connect() as conn:
            register_vector(conn)
            with conn.cursor() as cur:
                for meta, vec in zip(metadatas, vectors):
                    cur.execute(
                        f"INSERT INTO {self._table} (doc_id, chunk_id, text, embedding) "
                        f"VALUES (%s, %s, %s, %s)",
                        (meta["doc_id"], meta["chunk_id"], meta["text"], np.asarray(vec, dtype=np.float32)),
                    )
            conn.commit()

    def search(self, query_vec: list[float], k: int) -> list[RetrievedChunk]:
        from pgvector.psycopg import register_vector
        with self._connect() as conn:
            register_vector(conn)
            # <=> 是余弦距离（配 vector_cosine_ops）；相似度 = 1 - 距离
            rows = conn.execute(
                f"SELECT doc_id, chunk_id, text, 1 - (embedding <=> %s) AS score "
                f"FROM {self._table} ORDER BY embedding <=> %s LIMIT %s",
                (np.asarray(query_vec, dtype=np.float32),
                 np.asarray(query_vec, dtype=np.float32), k),
            ).fetchall()
        return [
            RetrievedChunk(doc_id=r[0], chunk_id=r[1], text=r[2], score=float(r[3]))
            for r in rows
        ]


def get_store(dim: int) -> VectorStore:
    """按 VECTOR_BACKEND 选择后端；内存后端会自动尝试从盘加载已建索引。"""
    backend = vector_backend()
    if backend == "pgvector":
        return PgVectorStore(dim=dim)
    return InMemoryStore().load()
