"""执行节点：按 Draft 的处置类型分发到对应的 mock 动作.

只在人工审批通过后才被 pipeline 调用（见 pipeline.approve）。
"""

from __future__ import annotations

from ticket_agent import mock_actions
from ticket_agent.models import (
    ActionResult,
    DISPOSITION_AUTO_RESOLVE,
    DISPOSITION_REASSIGN,
    Draft,
)


def execute(ticket_id: int, draft: Draft) -> ActionResult:
    """根据处置建议执行（mock）。"""
    if draft.disposition == DISPOSITION_AUTO_RESOLVE:
        return mock_actions.close_ticket(ticket_id, draft.reply_text)
    if draft.disposition == DISPOSITION_REASSIGN:
        team = draft.target_team or "l2-support"   # 兜底：没指定团队就丢给 L2
        return mock_actions.reassign_ticket(ticket_id, team)
    # 其余一律按升级处理
    return mock_actions.escalate_ticket(ticket_id, draft.reply_text)
