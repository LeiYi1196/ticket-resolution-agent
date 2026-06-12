"""Mock 执行动作 —— 红线所在.

本模块是 agent 唯一的「副作用出口」，但它**永远不接触真实系统**：
不 import / 调用任何真实工单系统、邮件、下单或外部写端点。它只记录日志、返回结构化结果。
真要接生产，把这里换成真实 API 即可，agent 其余部分不动 —— 这层隔离是有意的安全设计。
"""

from __future__ import annotations

import logging

from ticket_agent.models import ActionResult

logger = logging.getLogger("ticket_agent.mock_actions")


def close_ticket(ticket_id: int, resolution: str) -> ActionResult:
    """关单（mock）：只打日志。"""
    logger.info("MOCK close_ticket(ticket_id=%s) resolution=%r", ticket_id, resolution[:120])
    return ActionResult(
        action="close",
        status="ok",
        detail=f"Ticket #{ticket_id} closed with auto-generated resolution (mock, no real system touched).",
    )


def reassign_ticket(ticket_id: int, team: str) -> ActionResult:
    """转派（mock）：只打日志。"""
    logger.info("MOCK reassign_ticket(ticket_id=%s, team=%s)", ticket_id, team)
    return ActionResult(
        action="reassign",
        status="ok",
        detail=f"Ticket #{ticket_id} reassigned to '{team}' (mock, no real system touched).",
    )


def escalate_ticket(ticket_id: int, reason: str) -> ActionResult:
    """升级到人工 L2（mock）：只打日志。"""
    logger.info("MOCK escalate_ticket(ticket_id=%s) reason=%r", ticket_id, reason[:120])
    return ActionResult(
        action="escalate",
        status="ok",
        detail=f"Ticket #{ticket_id} escalated for human review (mock, no real system touched).",
    )
