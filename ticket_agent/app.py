"""FastAPI 入口：工单接收、人审 gate、SSE 流式草稿、mock 执行.

无 UI——CLI / curl 即可演示。沿用 car-sales 的约定：
- session_scope 依赖注入；
- 缺 ANTHROPIC_API_KEY 返回 **503**（配置问题，不是 bug）。
"""

from __future__ import annotations

import json

from fastapi import Depends, FastAPI, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ticket_agent import pipeline, store
from ticket_agent.kb.ingest import ingest
from ticket_agent.models import STATUS_AWAITING_APPROVAL, LogEntry, Ticket
from ticket_agent.nodes.classify import classify
from ticket_agent.nodes.draft import stream_draft
from ticket_agent.nodes.retrieve import retrieve
from ticket_agent.store import session_scope

app = FastAPI(title="Ticket-to-Resolution Agent")

# 进程启动即建表，保证首个请求前 schema 存在
store.get_engine()


# ── 请求模型 ────────────────────────────────────────────

class _NewTicket(BaseModel):
    subject: str
    body: str
    sender: str = "unknown@example.com"
    channel: str = "form"


class _Approve(BaseModel):
    edited_reply: str | None = None


class _Reject(BaseModel):
    note: str = ""


# ── 知识库 ────────────────────────────────────────────

@app.post("/kb/ingest")
def kb_ingest():
    """（重新）构建向量库：data/kb/*.md → chunk → embed → store。"""
    _, docs, chunks = ingest()
    return {"documents": docs, "chunks": chunks}


# ── 工单：同步接收（跑到人审 gate）────────────────────────

@app.post("/tickets")
def create_ticket(body: _NewTicket, session: Session = Depends(session_scope)):
    """接收工单 → 分类 → 检索 → 草稿 → 停在 awaiting_approval，返回完整状态。"""
    ticket = Ticket(subject=body.subject, body=body.body, sender=body.sender, channel=body.channel)
    try:
        tid = pipeline.run_to_gate(session, ticket)
    except RuntimeError as exc:
        # 缺 key —— 503 让调用方知道是配置问题
        raise HTTPException(status_code=503, detail=str(exc))
    session.flush()
    return store.ticket_to_dict(store.get_ticket(session, tid))


@app.get("/tickets/{ticket_id}")
def get_ticket(ticket_id: int, session: Session = Depends(session_scope)):
    """查工单完整状态 + 审计日志。"""
    row = store.get_ticket(session, ticket_id)
    if row is None:
        raise HTTPException(status_code=404, detail=f"ticket {ticket_id} not found")
    return store.ticket_to_dict(row)


# ── 工单：流式接收（SSE，逐 token 看 agent 工作）────────────

def _sse(event: str, data: dict) -> str:
    """SSE 单帧。"""
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False, default=str)}\n\n"


@app.post("/tickets/stream")
def create_ticket_stream(body: _NewTicket):
    """SSE 接收：先发 classified / retrieved 进度，再逐 token 吐草稿，最后停在人审 gate。"""
    ticket = Ticket(subject=body.subject, body=body.body, sender=body.sender, channel=body.channel)

    def gen():
        # 流式响应在端点返回后才消费，故手动管理 session 生命周期
        session = store.get_session()
        try:
            tid = store.create_ticket(session, ticket).id
            session.commit()

            # 1) 分类
            try:
                cls = classify(ticket)
            except RuntimeError as exc:
                yield _sse("error", {"detail": str(exc)})   # 缺 key
                return
            store.save_classification(session, tid, cls)
            store.add_log(session, LogEntry(ticket_id=tid, node="classify",
                          input_summary=ticket.subject,
                          output_summary=f"{cls.category} / {cls.priority}"))
            session.commit()
            yield _sse("status", {"stage": "classified", "ticket_id": tid,
                                  "category": cls.category, "priority": cls.priority})

            # 2) 检索
            chunks = retrieve(ticket)
            store.add_log(session, LogEntry(ticket_id=tid, node="retrieve",
                          input_summary=ticket.subject,
                          output_summary=f"top-{len(chunks)}"))
            session.commit()
            yield _sse("status", {"stage": "retrieved", "chunks": len(chunks),
                                  "chunk_ids": [c.chunk_id for c in chunks]})

            # 3) 逐 token 流式草稿
            final_draft = None
            for ev in stream_draft(ticket, chunks):
                if ev["type"] == "token":
                    yield _sse("token", {"text": ev["text"]})
                elif ev["type"] == "draft":
                    final_draft = ev["draft"]

            store.save_draft(session, tid, final_draft)
            store.add_log(session, LogEntry(ticket_id=tid, node="draft",
                          input_summary=f"{len(chunks)} chunks",
                          output_summary=f"disposition={final_draft.disposition}"))

            # 4) 停在人审 gate
            store.set_status(session, tid, STATUS_AWAITING_APPROVAL)
            store.add_log(session, LogEntry(ticket_id=tid, node="gate",
                          input_summary="awaiting human approval",
                          output_summary=STATUS_AWAITING_APPROVAL))
            session.commit()
            yield _sse("done", {"ticket_id": tid, "status": STATUS_AWAITING_APPROVAL,
                                "disposition": final_draft.disposition,
                                "target_team": final_draft.target_team})
        finally:
            session.close()

    return StreamingResponse(gen(), media_type="text/event-stream")


# ── 人审 gate ────────────────────────────────────────────

@app.post("/tickets/{ticket_id}/approve")
def approve_ticket(ticket_id: int, body: _Approve, session: Session = Depends(session_scope)):
    """人审通过 → 执行（mock）→ 返回动作结果与最终状态。"""
    try:
        result = pipeline.approve(session, ticket_id, edited_reply=body.edited_reply)
    except KeyError:
        raise HTTPException(status_code=404, detail=f"ticket {ticket_id} not found")
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    session.flush()
    row = store.get_ticket(session, ticket_id)
    return {"action": result.action, "status": result.status,
            "detail": result.detail, "ticket_status": row.status}


@app.post("/tickets/{ticket_id}/reject")
def reject_ticket(ticket_id: int, body: _Reject, session: Session = Depends(session_scope)):
    """人审驳回 → 不执行任何动作。"""
    try:
        pipeline.reject(session, ticket_id, note=body.note)
    except KeyError:
        raise HTTPException(status_code=404, detail=f"ticket {ticket_id} not found")
    return {"ticket_status": "closed_no_action"}
