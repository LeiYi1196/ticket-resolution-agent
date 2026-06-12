"""FastAPI 端到端离线测试：ingest → 接收 → 人审 → 执行，含 SSE 与 503。"""

from __future__ import annotations

import importlib
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from ticket_agent import store
from ticket_agent.kb.embed import FakeEmbedder
from tests.conftest import FakeClient, classify_resp, draft_resp


@pytest.fixture
def api(tmp_path, monkeypatch):
    """临时 DB + 内存向量库 + FakeEmbedder 的 TestClient（不碰真实 ML / LLM）。"""
    monkeypatch.setenv("DB_PATH", str(tmp_path / "t.db"))
    monkeypatch.setenv("VECTORSTORE_DIR", str(tmp_path / "vs"))
    monkeypatch.setenv("VECTOR_BACKEND", "memory")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test-stub")

    # 把两处 get_embedder 都换成 FakeEmbedder（零下载、零依赖）
    fake = lambda: FakeEmbedder(dim=512)
    monkeypatch.setattr("ticket_agent.kb.ingest.get_embedder", fake)
    monkeypatch.setattr("ticket_agent.nodes.retrieve.get_embedder", fake)

    store.reset_engine()
    from ticket_agent import app as app_mod
    importlib.reload(app_mod)
    client = TestClient(app_mod.app)
    # 先建 KB 索引
    assert client.post("/kb/ingest").json()["chunks"] > 0
    yield client
    store.reset_engine()


def test_ingest_returns_counts(api):
    r = api.post("/kb/ingest")
    assert r.status_code == 200
    assert r.json()["documents"] >= 5


def test_full_flow_create_approve(api):
    with patch("anthropic.Anthropic") as m:
        m.return_value = FakeClient([classify_resp(category="network_vpn", priority="P2"),
                                     draft_resp(disposition="auto_resolve")])
        r = api.post("/tickets", json={"subject": "Can't connect to VPN",
                                       "body": "GlobalProtect failed after password change"})
    assert r.status_code == 200
    data = r.json()
    tid = data["ticket_id"]
    assert data["status"] == "awaiting_approval"
    assert data["classification"]["category"] == "network_vpn"
    assert data["draft"]["reply_text"]
    assert data["action"] is None             # gate 前不执行

    # 审批 → 关单
    r2 = api.post(f"/tickets/{tid}/approve", json={})
    assert r2.status_code == 200
    assert r2.json()["ticket_status"] == "resolved"

    # 查询：状态与审计日志齐全
    r3 = api.get(f"/tickets/{tid}")
    assert r3.json()["status"] == "resolved"
    assert any(log["node"] == "execute" for log in r3.json()["audit_log"])


def test_reject_flow(api):
    with patch("anthropic.Anthropic") as m:
        m.return_value = FakeClient([classify_resp(), draft_resp()])
        tid = api.post("/tickets", json={"subject": "x", "body": "y"}).json()["ticket_id"]
    r = api.post(f"/tickets/{tid}/reject", json={"note": "nope"})
    assert r.json()["ticket_status"] == "closed_no_action"
    assert api.get(f"/tickets/{tid}").json()["action"] is None


def test_missing_key_returns_503(api, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    # 让 _env 不要再从 .env 兜回 key
    import ticket_agent._env as env_mod
    env_mod._dotenv_loaded = True
    with patch("anthropic.Anthropic") as m:
        m.return_value = FakeClient([classify_resp()])
        r = api.post("/tickets", json={"subject": "x", "body": "y"})
    assert r.status_code == 503
    assert "ANTHROPIC_API_KEY" in r.json()["detail"]


def test_stream_emits_status_token_done(api):
    with patch("anthropic.Anthropic") as m:
        m.return_value = FakeClient(
            [classify_resp(category="hardware", priority="P2")],
            stream_tokens=["Please ", "stop ", "using ", "the device."],
            stream_meta={"disposition": "reassign", "target_team": "hardware-support",
                         "cited_chunk_ids": ["hardware-support#0"]},
        )
        r = api.post("/tickets/stream", json={"subject": "Battery swelling",
                                              "body": "My laptop is bulging and hot"})
    assert r.status_code == 200
    body = r.text
    assert "event: status" in body
    assert "event: token" in body
    assert "event: done" in body
    assert "<<<META>>>" not in body           # 分隔符不外泄
    assert "classified" in body and "retrieved" in body
