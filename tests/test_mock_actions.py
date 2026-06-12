"""红线测试：执行动作永远是 mock，且 execute 按处置正确分发。"""

from __future__ import annotations

from ticket_agent import mock_actions
from ticket_agent.models import Draft
from ticket_agent.nodes.execute import execute


def test_mock_actions_are_always_mock_source():
    assert mock_actions.close_ticket(1, "done").source == "mock"
    assert mock_actions.reassign_ticket(1, "networking").source == "mock"
    assert mock_actions.escalate_ticket(1, "needs human").source == "mock"


def test_execute_dispatches_by_disposition():
    d_close = Draft("reply", "auto_resolve", None, [])
    d_reassign = Draft("reply", "reassign", "security", [])
    d_escalate = Draft("reply", "escalate", None, [])
    assert execute(1, d_close).action == "close"
    assert execute(1, d_reassign).action == "reassign"
    assert execute(1, d_escalate).action == "escalate"


def test_reassign_without_team_falls_back_to_l2():
    d = Draft("reply", "reassign", None, [])     # 没指定团队
    assert "l2-support" in execute(1, d).detail
