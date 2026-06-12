"""KB / RAG 离线测试：分块、embedding、向量检索。"""

from __future__ import annotations

from ticket_agent.kb.chunk import chunk_markdown
from ticket_agent.kb.embed import FakeEmbedder
from ticket_agent.kb.vectorstore import InMemoryStore
from ticket_agent.models import Ticket
from ticket_agent.nodes.retrieve import retrieve


def test_chunk_markdown_splits_and_overlaps():
    text = "# Title\n\n" + "\n\n".join(f"para {i} " + "word " * 80 for i in range(5))
    chunks = chunk_markdown("doc", text, chunk_tokens=100, chunk_overlap=20)
    assert len(chunks) >= 2
    assert all(c.doc_id == "doc" for c in chunks)
    assert all(c.chunk_id.startswith("doc#") for c in chunks)
    # 每块不超过上限太多
    assert all(len(c.text.split()) <= 100 for c in chunks)


def test_fake_embedder_deterministic_and_dim():
    emb = FakeEmbedder(dim=32)
    a = emb.embed(["vpn connection failed"])[0]
    b = emb.embed(["vpn connection failed"])[0]
    assert a == b
    assert len(a) == 32


def test_inmemory_store_cosine_ranking():
    emb = FakeEmbedder(dim=64)
    store = InMemoryStore()
    metas = [
        {"doc_id": "a", "chunk_id": "a#0", "text": "vpn globalprotect connection failed portal"},
        {"doc_id": "b", "chunk_id": "b#0", "text": "laptop battery swelling hardware power"},
    ]
    store.add(metas, emb.embed([m["text"] for m in metas]))
    hits = store.search(emb.embed(["vpn connection failed"])[0], k=2)
    assert hits[0].chunk_id == "a#0"          # VPN 文本应排第一
    assert hits[0].score >= hits[1].score


def test_retrieve_finds_vpn_runbook(kb_store, fake_embedder):
    ticket = Ticket(subject="Can't connect to VPN",
                    body="GlobalProtect connection failed all morning")
    hits = retrieve(ticket, embedder=fake_embedder, store=kb_store, k=4)
    assert hits
    # 命中的片段里应当出现 vpn-access 这篇 runbook
    assert any(h.doc_id == "vpn-access" for h in hits)
