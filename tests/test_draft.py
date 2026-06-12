"""草稿节点离线测试：非流式结构化 + 流式 token 解析。"""

from __future__ import annotations

from ticket_agent.models import RetrievedChunk, Ticket
from ticket_agent.nodes.draft import draft, stream_draft
from tests.conftest import FakeClient, draft_resp


def _chunks():
    return [RetrievedChunk(doc_id="vpn-access", chunk_id="vpn-access#0",
                           text="Re-enter credentials after a password change.", score=0.9)]


def test_draft_non_stream_structured():
    client = FakeClient([draft_resp(reply="Re-enter your credentials.",
                                    disposition="auto_resolve", cited=["vpn-access#0"])])
    d = draft(Ticket(subject="vpn", body="failed"), _chunks(), client=client)
    assert d.disposition == "auto_resolve"
    assert "credentials" in d.reply_text
    assert d.cited_chunk_ids == ["vpn-access#0"]


def test_stream_draft_yields_tokens_then_draft():
    client = FakeClient(stream_tokens=["Hi, ", "please ", "re-enter ", "credentials."],
                        stream_meta={"disposition": "reassign", "target_team": "identity",
                                     "cited_chunk_ids": ["vpn-access#0"]})
    events = list(stream_draft(Ticket(subject="vpn", body="failed"), _chunks(), client=client))

    tokens = [e["text"] for e in events if e["type"] == "token"]
    drafts = [e["draft"] for e in events if e["type"] == "draft"]

    # 正文 token 不应泄漏 META 分隔符
    joined = "".join(tokens)
    assert "<<<META>>>" not in joined
    assert "credentials" in joined
    # 末尾产出结构化 Draft，处置来自 META 尾巴
    assert len(drafts) == 1
    assert drafts[0].disposition == "reassign"
    assert drafts[0].target_team == "identity"


def test_stream_draft_bad_meta_falls_back_to_escalate():
    client = FakeClient(stream_tokens=["text only"], stream_meta=None)
    # 用一个不合法 JSON 尾巴
    client.messages._stream_meta = "not-json"  # type: ignore[attr-defined]

    # _FakeStream 会 json.dumps(meta)；这里直接塞字符串模拟坏数据
    events = list(stream_draft(Ticket(subject="x", body="y"), _chunks(), client=client))
    d = [e["draft"] for e in events if e["type"] == "draft"][0]
    # "not-json" 经 json.dumps 变成合法的 JSON 字符串字面量，解析后不是 dict → 兜底 escalate
    assert d.disposition == "escalate"
