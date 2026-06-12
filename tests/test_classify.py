"""分类节点离线测试（注入 FakeClient）。"""

from __future__ import annotations

import pytest

from ticket_agent.models import Ticket
from ticket_agent.nodes.classify import classify
from tests.conftest import FakeClient, classify_resp, tool_use


def test_classify_parses_tool_use():
    client = FakeClient([classify_resp(category="account_security", priority="P1",
                                       confidence=0.95, rationale="clicked phishing link")])
    c = classify(Ticket(subject="I clicked a phishing link", body="entered my password"),
                 client=client)
    assert c.category == "account_security"
    assert c.priority == "P1"
    assert c.confidence == 0.95
    assert c.source == "llm"


def test_classify_raises_without_tool_call():
    # 模型没有按要求调用工具 → 报错（防止静默错误）
    bad = type("R", (), {"stop_reason": "end_turn", "content": []})()
    client = FakeClient([bad])
    with pytest.raises(RuntimeError):
        classify(Ticket(subject="x", body="y"), client=client)


def test_classify_forces_tool_choice():
    # 确认确实传了 tool_choice（强制结构化输出）
    captured = {}

    class _Spy(FakeClient):
        def __init__(self):
            super().__init__([classify_resp()])
            orig = self.messages.create

            def create(**kwargs):
                captured.update(kwargs)
                return orig(**kwargs)
            self.messages.create = create

    classify(Ticket(subject="vpn", body="down"), client=_Spy())
    assert captured["tool_choice"]["name"] == "classify_ticket"
