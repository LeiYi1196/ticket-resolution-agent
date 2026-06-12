"""评测离线测试：分类准确率算法 + faithfulness（stub 判官）。"""

from __future__ import annotations

from ticket_agent import eval as ev
from ticket_agent.models import RetrievedChunk
from tests.conftest import FakeClient, classify_resp, draft_resp


def test_classification_scores_perfect():
    records = [
        {"subject": "vpn down", "body": "...", "category": "network_vpn", "priority": "P2"},
        {"subject": "locked out", "body": "...", "category": "password_reset", "priority": "P2"},
    ]
    # 让 FakeClient 依次返回与 gold 一致的分类
    client = FakeClient([
        classify_resp(category="network_vpn", priority="P2"),
        classify_resp(category="password_reset", priority="P2"),
    ])
    res = ev.classification_scores(records, client=client)
    assert res["category_accuracy"] == 1.0
    assert res["priority_exact"] == 1.0
    assert res["confusions"] == []


def test_classification_scores_priority_within1():
    records = [{"subject": "s", "body": "b", "category": "hardware", "priority": "P2"}]
    client = FakeClient([classify_resp(category="hardware", priority="P3")])  # 差一档
    res = ev.classification_scores(records, client=client)
    assert res["category_accuracy"] == 1.0
    assert res["priority_exact"] == 0.0
    assert res["priority_within1"] == 1.0     # P2 vs P3 在 ±1 内


def test_faithfulness_scores_with_stub_judge(fake_embedder, kb_store):
    records = [{"subject": "Can't connect to VPN", "body": "GlobalProtect failed",
                "category": "network_vpn", "priority": "P2"}]
    client = FakeClient([draft_resp(reply="Re-enter your credentials.")])
    stub_judge = lambda reply, chunks, client=None: 0.83
    res = ev.faithfulness_scores(records, client=client, judge=stub_judge,
                                 embedder=fake_embedder, store=kb_store, limit=1)
    assert res["n"] == 1
    assert abs(res["mean_faithfulness"] - 0.83) < 1e-9


def test_judge_faithfulness_parses_score():
    from tests.conftest import judge_resp
    client = FakeClient([judge_resp(0.5)])
    chunks = [RetrievedChunk("d", "d#0", "text", 0.9)]
    assert ev.judge_faithfulness("reply", chunks, client=client) == 0.5


def test_format_scorecard_contains_metrics():
    cls = {"n": 20, "category_accuracy": 0.9, "priority_exact": 0.75,
           "priority_within1": 0.95, "confusions": ["a→b (x)"]}
    faith = {"n": 6, "mean_faithfulness": 0.88, "scores": []}
    out = ev.format_scorecard(cls, faith)
    assert "Category accuracy" in out
    assert "Mean faithfulness" in out
    assert "a→b" in out
