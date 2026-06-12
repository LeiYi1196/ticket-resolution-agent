"""共享测试夹具与假对象.

全程不碰真实 Anthropic / 真实 embedding 模型：
- LLM 用 FakeClient（messages.create 返回预置的 tool_use；messages.stream 返回假流）。
- embedding 用 FakeEmbedder（确定性 hash），向量库用 InMemoryStore。
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from ticket_agent import store
from ticket_agent.kb.embed import FakeEmbedder
from ticket_agent.kb.ingest import ingest
from ticket_agent.kb.vectorstore import InMemoryStore


# ── 假 LLM 响应构造器 ────────────────────────────────────

def tool_use(name: str, inp: dict, block_id: str = "toolu_1"):
    """构造一个 stop_reason=tool_use 的响应。"""
    block = SimpleNamespace(type="tool_use", name=name, id=block_id, input=inp)
    return SimpleNamespace(stop_reason="tool_use", content=[block])


def classify_resp(category="network_vpn", priority="P2", confidence=0.9, rationale="reason"):
    return tool_use("classify_ticket", {
        "category": category, "priority": priority,
        "confidence": confidence, "rationale": rationale,
    })


def draft_resp(reply="Please try restarting the VPN client.",
               disposition="auto_resolve", target_team=None, cited=None):
    return tool_use("submit_draft", {
        "reply_text": reply, "disposition": disposition,
        "target_team": target_team, "cited_chunk_ids": cited or ["vpn-access#0"],
    })


def judge_resp(score=1.0):
    return tool_use("score_faithfulness", {"score": score})


class _FakeStream:
    """模拟 client.messages.stream(...) 的上下文管理器。"""

    def __init__(self, reply_tokens: list[str], meta: dict):
        self._reply_tokens = reply_tokens
        self._meta = meta

    @property
    def text_stream(self):
        # 先吐回复正文 token，再吐 <<<META>>> 分隔符与 JSON 尾巴
        for t in self._reply_tokens:
            yield t
        yield "\n<<<META>>>"
        yield json.dumps(self._meta)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class _Messages:
    def __init__(self, create_responses, stream_tokens, stream_meta):
        self._create = list(create_responses)
        self._stream_tokens = stream_tokens
        self._stream_meta = stream_meta

    def create(self, **kwargs):
        return self._create.pop(0)

    def stream(self, **kwargs):
        return _FakeStream(self._stream_tokens, self._stream_meta)


class FakeClient:
    """注入 pipeline / nodes 的假 Anthropic 客户端。"""

    def __init__(self, create_responses=(), stream_tokens=("Hi, ", "please ", "restart."),
                 stream_meta=None):
        self.messages = _Messages(
            create_responses,
            list(stream_tokens),
            stream_meta or {"disposition": "auto_resolve", "target_team": None,
                            "cited_chunk_ids": ["vpn-access#0"]},
        )


# ── 夹具 ────────────────────────────────────────────────

@pytest.fixture
def db_session(tmp_path, monkeypatch):
    """临时 SQLite 工单库。"""
    monkeypatch.setenv("DB_PATH", str(tmp_path / "t.db"))
    store.reset_engine()
    s = store.get_session()
    yield s
    s.close()
    store.reset_engine()


@pytest.fixture
def fake_embedder():
    # 维度调大以降低 hash 碰撞，让真实 KB 检索里词重合度占主导
    return FakeEmbedder(dim=512)


@pytest.fixture
def kb_store(fake_embedder, tmp_path):
    """用 FakeEmbedder 把真实 KB 入库到内存向量库（落盘到 tmp，避免污染 repo）。"""
    s = InMemoryStore(persist_dir=tmp_path / "vs")
    ingest(embedder=fake_embedder, store=s)
    return s
