"""工单 + 审计日志持久化（SQLAlchemy / SQLite 默认）.

沿用 car-sales-dashboard 的 session_scope() 依赖注入写法：engine 单例、按需建表、
commit-on-success / rollback-on-error。工单状态与每个节点的产出都落盘，
这样人工审批 gate 才是「真」的——pipeline 跑到 awaiting_approval 落盘后即返回，
approve/reject 是另一次独立调用。
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

from sqlalchemy import (
    Column,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    create_engine,
)
from sqlalchemy.orm import DeclarativeBase, Session, relationship, sessionmaker

from ticket_agent.models import (
    ActionResult,
    Classification,
    Draft,
    LogEntry,
    STATUS_RECEIVED,
    Ticket,
)

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DB_PATH = ROOT / "data" / "app.db"


def _database_url() -> str:
    """工单库连接串。默认 SQLite；DB_PATH 可覆盖路径。"""
    path = Path(os.environ.get("DB_PATH", str(DEFAULT_DB_PATH)))
    path.parent.mkdir(parents=True, exist_ok=True)
    return f"sqlite:///{path}"


class Base(DeclarativeBase):
    pass


class TicketRow(Base):
    __tablename__ = "tickets"

    id = Column(Integer, primary_key=True)
    # 工单原文
    subject = Column(String, nullable=False)
    body = Column(Text, nullable=False)
    sender = Column(String, nullable=False)
    channel = Column(String, default="email")
    language = Column(String, default="en")
    created_at = Column(String, nullable=False)
    status = Column(String, nullable=False, default=STATUS_RECEIVED)
    # 分类结果
    category = Column(String)
    priority = Column(String)
    confidence = Column(Float)
    rationale = Column(Text)
    # 草稿 + 处置
    draft_reply = Column(Text)
    disposition = Column(String)
    target_team = Column(String)
    cited_chunk_ids = Column(Text)        # JSON list
    # 执行结果（人审通过后才会有）
    action = Column(String)
    action_status = Column(String)
    action_detail = Column(Text)
    executed_at = Column(String)
    updated_at = Column(DateTime, default=lambda: datetime.now(timezone.utc))

    logs = relationship("AuditLogRow", back_populates="ticket", cascade="all, delete-orphan")


class AuditLogRow(Base):
    """全程审计日志：每个节点产出一条。"""
    __tablename__ = "audit_log"

    id = Column(Integer, primary_key=True)
    ticket_id = Column(Integer, ForeignKey("tickets.id"), index=True)
    node = Column(String, nullable=False)
    input_summary = Column(Text)
    output_summary = Column(Text)
    timestamp = Column(String, nullable=False)

    ticket = relationship("TicketRow", back_populates="logs")


_engine = None
_SessionLocal: sessionmaker | None = None


def get_engine():
    global _engine, _SessionLocal
    if _engine is None:
        url = _database_url()
        connect_args = {"check_same_thread": False} if url.startswith("sqlite") else {}
        _engine = create_engine(url, connect_args=connect_args, future=True)
        _SessionLocal = sessionmaker(bind=_engine, autoflush=False, expire_on_commit=False)
        Base.metadata.create_all(_engine)
    return _engine


def get_session() -> Session:
    get_engine()
    assert _SessionLocal is not None
    return _SessionLocal()


def session_scope() -> Iterator[Session]:
    """FastAPI 依赖：yield 一个 Session，成功 commit / 异常 rollback / 最后 close。"""
    s = get_session()
    try:
        yield s
        s.commit()
    except Exception:
        s.rollback()
        raise
    finally:
        s.close()


def reset_engine() -> None:
    """测试辅助：丢弃 engine 单例，下次按新的 DB_PATH 重建。"""
    global _engine, _SessionLocal
    _engine = None
    _SessionLocal = None


# ── 工单读写 ────────────────────────────────────────────

def create_ticket(session: Session, ticket: Ticket) -> TicketRow:
    """落盘一张新工单（status=received）。"""
    row = TicketRow(
        subject=ticket.subject,
        body=ticket.body,
        sender=ticket.sender,
        channel=ticket.channel,
        language=ticket.language,
        created_at=ticket.created_at,
        status=STATUS_RECEIVED,
    )
    session.add(row)
    session.flush()  # 拿到 row.id
    return row


def save_classification(session: Session, ticket_id: int, c: Classification) -> None:
    row = session.get(TicketRow, ticket_id)
    row.category = c.category
    row.priority = c.priority
    row.confidence = c.confidence
    row.rationale = c.rationale


def save_draft(session: Session, ticket_id: int, d: Draft) -> None:
    row = session.get(TicketRow, ticket_id)
    row.draft_reply = d.reply_text
    row.disposition = d.disposition
    row.target_team = d.target_team
    row.cited_chunk_ids = json.dumps(d.cited_chunk_ids, ensure_ascii=False)


def save_action(session: Session, ticket_id: int, a: ActionResult) -> None:
    row = session.get(TicketRow, ticket_id)
    row.action = a.action
    row.action_status = a.status
    row.action_detail = a.detail
    row.executed_at = a.executed_at


def set_status(session: Session, ticket_id: int, status: str) -> None:
    row = session.get(TicketRow, ticket_id)
    row.status = status
    row.updated_at = datetime.now(timezone.utc)


def add_log(session: Session, entry: LogEntry) -> None:
    """写一条审计日志。"""
    session.add(
        AuditLogRow(
            ticket_id=entry.ticket_id,
            node=entry.node,
            input_summary=entry.input_summary,
            output_summary=entry.output_summary,
            timestamp=entry.timestamp,
        )
    )


def get_ticket(session: Session, ticket_id: int) -> TicketRow | None:
    return session.get(TicketRow, ticket_id)


def ticket_to_dict(row: TicketRow) -> dict:
    """工单行 → 可 JSON 序列化的 dict（含审计日志）。"""
    cited = json.loads(row.cited_chunk_ids) if row.cited_chunk_ids else []
    return {
        "ticket_id": row.id,
        "subject": row.subject,
        "sender": row.sender,
        "channel": row.channel,
        "status": row.status,
        "classification": (
            {
                "category": row.category,
                "priority": row.priority,
                "confidence": row.confidence,
                "rationale": row.rationale,
            }
            if row.category
            else None
        ),
        "draft": (
            {
                "reply_text": row.draft_reply,
                "disposition": row.disposition,
                "target_team": row.target_team,
                "cited_chunk_ids": cited,
            }
            if row.draft_reply
            else None
        ),
        "action": (
            {
                "action": row.action,
                "status": row.action_status,
                "detail": row.action_detail,
                "executed_at": row.executed_at,
            }
            if row.action
            else None
        ),
        "audit_log": [
            {
                "node": log.node,
                "input": log.input_summary,
                "output": log.output_summary,
                "timestamp": log.timestamp,
            }
            for log in sorted(row.logs, key=lambda x: x.id)
        ],
    }
