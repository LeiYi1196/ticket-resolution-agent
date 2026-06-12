"""检索节点：工单文本 → embedding → 向量库 top-k。

不碰 LLM：纯 RAG 检索。embedder/store 可注入，便于测试用 Fake/InMemory。
"""

from __future__ import annotations

from ticket_agent.config import load_settings
from ticket_agent.kb.embed import Embedder, get_embedder
from ticket_agent.kb.vectorstore import VectorStore, get_store
from ticket_agent.models import RetrievedChunk, Ticket


def retrieve(ticket: Ticket,
             embedder: Embedder | None = None,
             store: VectorStore | None = None,
             k: int | None = None) -> list[RetrievedChunk]:
    """对工单文本做语义检索，返回最相关的 top-k KB 片段。"""
    embedder = embedder or get_embedder()
    store = store if store is not None else get_store(dim=embedder.dim)
    k = k or load_settings()["retrieval"]["top_k"]

    query_vec = embedder.embed([ticket.text])[0]
    return store.search(query_vec, k)
