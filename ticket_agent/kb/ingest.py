"""KB 入库：data/kb/*.md → chunk → embed → vector store。

可作模块运行：`python -m ticket_agent.kb.ingest`
内存后端会把索引落盘到 data/vectorstore/，供后续查询进程（CLI / uvicorn）加载。
"""

from __future__ import annotations

from pathlib import Path

from ticket_agent.config import vector_backend
from ticket_agent.kb.chunk import chunk_markdown
from ticket_agent.kb.embed import Embedder, get_embedder
from ticket_agent.kb.vectorstore import InMemoryStore, VectorStore, get_store

ROOT = Path(__file__).resolve().parent.parent.parent
KB_DIR = ROOT / "data" / "kb"


def ingest(kb_dir: Path | None = None,
           embedder: Embedder | None = None,
           store: VectorStore | None = None) -> tuple[VectorStore, int, int]:
    """把 KB 目录下所有 .md 切块、embedding、写入向量库。

    返回 (store, 文档数, 片段数)。embedder/store 可注入，便于测试用 Fake/InMemory。
    """
    kb_dir = kb_dir or KB_DIR
    embedder = embedder or get_embedder()
    store = store if store is not None else get_store(dim=embedder.dim)

    store.reset()
    metadatas: list[dict] = []
    texts: list[str] = []
    doc_count = 0

    for md in sorted(kb_dir.glob("*.md")):
        doc_id = md.stem
        doc_count += 1
        for ch in chunk_markdown(doc_id, md.read_text(encoding="utf-8")):
            metadatas.append({"doc_id": ch.doc_id, "chunk_id": ch.chunk_id, "text": ch.text})
            texts.append(ch.text)

    if texts:
        vectors = embedder.embed(texts)
        store.add(metadatas, vectors)

    # 内存后端：落盘以便跨进程复用
    if isinstance(store, InMemoryStore):
        store.save()

    return store, doc_count, len(texts)


def main() -> None:
    store, docs, chunks = ingest()
    print(f"Ingested {docs} documents → {chunks} chunks into '{vector_backend()}' vector store.")
    if isinstance(store, InMemoryStore):
        print("Index persisted to data/vectorstore/ (memory backend).")


if __name__ == "__main__":
    main()
