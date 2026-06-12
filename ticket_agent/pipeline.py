"""编排器：把工单按节点推进，并在人工审批 gate 处停下.

关键设计——审批 gate 是「真」的：
    run_to_gate() 跑 classify → retrieve → draft，把每个节点产出和审计日志落盘，
    然后把状态置为 awaiting_approval 就**返回**。任何「执行」(关单/转派/升级) 都不会发生。
    approve() / reject() 是另一次独立调用；只有 approve 之后 execute 节点才运行。
    这样 HTTP 端两条 curl（先 POST /tickets，人看完再 POST /approve）就能演示人审闭环。
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from ticket_agent import store
from ticket_agent.models import (
    ActionResult,
    DISPOSITION_AUTO_RESOLVE,
    DISPOSITION_REASSIGN,
    Draft,
    LogEntry,
    STATUS_AWAITING_APPROVAL,
    STATUS_ESCALATED,
    STATUS_REASSIGNED,
    STATUS_REJECTED,
    STATUS_RESOLVED,
    Ticket,
)
from ticket_agent.nodes.classify import classify
from ticket_agent.nodes.draft import draft as draft_node
from ticket_agent.nodes.execute import execute
from ticket_agent.nodes.retrieve import retrieve


def run_to_gate(session: Session, ticket: Ticket,
                embedder=None, store_=None, client=None) -> int:
    """收到工单 → 分类 → 检索 → 草稿 → 落盘并停在 awaiting_approval。返回 ticket_id。"""
    row = store.create_ticket(session, ticket)
    tid = row.id

    # 1) 分类 + 定优先级
    cls = classify(ticket, client=client)
    store.save_classification(session, tid, cls)
    store.add_log(session, LogEntry(
        ticket_id=tid, node="classify",
        input_summary=ticket.subject,
        output_summary=f"{cls.category} / {cls.priority} (conf={cls.confidence:.2f})",
    ))

    # 2) RAG 检索
    chunks = retrieve(ticket, embedder=embedder, store=store_)
    store.add_log(session, LogEntry(
        ticket_id=tid, node="retrieve",
        input_summary=ticket.subject,
        output_summary=f"top-{len(chunks)}: " + ", ".join(c.chunk_id for c in chunks),
    ))

    # 3) 生成草稿 + 处置建议（非流式，结构化）
    d = draft_node(ticket, chunks, client=client)
    store.save_draft(session, tid, d)
    store.add_log(session, LogEntry(
        ticket_id=tid, node="draft",
        input_summary=f"{len(chunks)} chunks",
        output_summary=f"disposition={d.disposition} team={d.target_team} cites={d.cited_chunk_ids}",
    ))

    # 4) 停在人审 gate（不执行任何动作）
    store.set_status(session, tid, STATUS_AWAITING_APPROVAL)
    store.add_log(session, LogEntry(
        ticket_id=tid, node="gate",
        input_summary="awaiting human approval",
        output_summary=STATUS_AWAITING_APPROVAL,
    ))
    return tid


def _load_draft(row) -> Draft:
    """从工单行重建 Draft（approve 时用）。"""
    import json
    cited = json.loads(row.cited_chunk_ids) if row.cited_chunk_ids else []
    return Draft(
        reply_text=row.draft_reply or "",
        disposition=row.disposition or "",
        target_team=row.target_team,
        cited_chunk_ids=cited,
    )


def _final_status(disposition: str) -> str:
    if disposition == DISPOSITION_AUTO_RESOLVE:
        return STATUS_RESOLVED
    if disposition == DISPOSITION_REASSIGN:
        return STATUS_REASSIGNED
    return STATUS_ESCALATED


def approve(session: Session, ticket_id: int, edited_reply: str | None = None) -> ActionResult:
    """人审通过 → 执行（mock）→ 落盘最终状态。edited_reply 可覆盖草稿正文。"""
    row = store.get_ticket(session, ticket_id)
    if row is None:
        raise KeyError(f"ticket {ticket_id} not found")
    if row.status != STATUS_AWAITING_APPROVAL:
        raise ValueError(f"ticket {ticket_id} is '{row.status}', not awaiting approval")

    d = _load_draft(row)
    if edited_reply is not None:
        # 人工改写了回复 —— 以人改后的为准
        store.save_draft(session, ticket_id, Draft(
            reply_text=edited_reply, disposition=d.disposition,
            target_team=d.target_team, cited_chunk_ids=d.cited_chunk_ids,
        ))
        d = Draft(reply_text=edited_reply, disposition=d.disposition,
                  target_team=d.target_team, cited_chunk_ids=d.cited_chunk_ids)

    result = execute(ticket_id, d)
    store.save_action(session, ticket_id, result)
    final = _final_status(d.disposition)
    store.set_status(session, ticket_id, final)
    store.add_log(session, LogEntry(
        ticket_id=ticket_id, node="execute",
        input_summary=f"approved; disposition={d.disposition}",
        output_summary=f"{result.action}:{result.status} → {final}",
    ))
    return result


def reject(session: Session, ticket_id: int, note: str = "") -> None:
    """人审驳回 → 不执行任何动作，置为 closed_no_action。"""
    row = store.get_ticket(session, ticket_id)
    if row is None:
        raise KeyError(f"ticket {ticket_id} not found")
    store.set_status(session, ticket_id, STATUS_REJECTED)
    store.add_log(session, LogEntry(
        ticket_id=ticket_id, node="gate",
        input_summary="rejected by human" + (f": {note}" if note else ""),
        output_summary=STATUS_REJECTED,
    ))
