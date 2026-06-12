"""编排器离线测试：跑到 gate → 审批 / 驳回 的状态机。"""

from __future__ import annotations

import pytest

from ticket_agent import pipeline, store
from ticket_agent.models import (
    STATUS_AWAITING_APPROVAL,
    STATUS_REASSIGNED,
    STATUS_REJECTED,
    STATUS_RESOLVED,
    Ticket,
)
from tests.conftest import FakeClient, classify_resp, draft_resp


def _run(db_session, fake_embedder, kb_store, draft_kwargs):
    client = FakeClient([classify_resp(), draft_resp(**draft_kwargs)])
    ticket = Ticket(subject="Can't connect to VPN", body="GlobalProtect failed after password change")
    tid = pipeline.run_to_gate(db_session, ticket, embedder=fake_embedder,
                               store_=kb_store, client=client)
    db_session.commit()
    return tid


def test_run_to_gate_stops_at_approval(db_session, fake_embedder, kb_store):
    tid = _run(db_session, fake_embedder, kb_store, {"disposition": "auto_resolve"})
    row = store.get_ticket(db_session, tid)
    assert row.status == STATUS_AWAITING_APPROVAL
    assert row.category == "network_vpn"
    assert row.draft_reply
    assert row.action is None                 # gate 之前绝不执行
    # 审计日志覆盖每个节点
    nodes = {log.node for log in row.logs}
    assert {"classify", "retrieve", "draft", "gate"} <= nodes


def test_approve_auto_resolve_closes(db_session, fake_embedder, kb_store):
    tid = _run(db_session, fake_embedder, kb_store, {"disposition": "auto_resolve"})
    result = pipeline.approve(db_session, tid)
    db_session.commit()
    assert result.action == "close"
    assert result.source == "mock"            # 红线：永远是 mock
    assert store.get_ticket(db_session, tid).status == STATUS_RESOLVED


def test_approve_reassign_sets_team(db_session, fake_embedder, kb_store):
    tid = _run(db_session, fake_embedder, kb_store,
               {"disposition": "reassign", "target_team": "networking"})
    result = pipeline.approve(db_session, tid)
    db_session.commit()
    assert result.action == "reassign"
    assert "networking" in result.detail
    assert store.get_ticket(db_session, tid).status == STATUS_REASSIGNED


def test_reject_takes_no_action(db_session, fake_embedder, kb_store):
    tid = _run(db_session, fake_embedder, kb_store, {"disposition": "auto_resolve"})
    pipeline.reject(db_session, tid, note="not appropriate")
    db_session.commit()
    row = store.get_ticket(db_session, tid)
    assert row.status == STATUS_REJECTED
    assert row.action is None


def test_approve_twice_is_rejected(db_session, fake_embedder, kb_store):
    tid = _run(db_session, fake_embedder, kb_store, {"disposition": "auto_resolve"})
    pipeline.approve(db_session, tid)
    db_session.commit()
    # 已结案，再次 approve 应报错（状态机保护）
    with pytest.raises(ValueError):
        pipeline.approve(db_session, tid)


def test_approve_with_edited_reply(db_session, fake_embedder, kb_store):
    tid = _run(db_session, fake_embedder, kb_store, {"disposition": "auto_resolve"})
    pipeline.approve(db_session, tid, edited_reply="Human-edited reply.")
    db_session.commit()
    assert store.get_ticket(db_session, tid).draft_reply == "Human-edited reply."
