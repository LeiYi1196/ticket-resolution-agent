"""数据契约（frozen dataclasses）.

约定：
- 凡 LLM 产出的对象都带 `source` 字段（默认 "llm"），便于审计「这条结论是谁给的」。
- 这些是流转用的内存契约；落盘表结构见 store.py。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone


# ── 工单状态机 ────────────────────────────────────────────
# received → classified → retrieved → drafted → awaiting_approval
#   ├─ approved → executing → resolved | reassigned
#   └─ rejected → closed_no_action
STATUS_RECEIVED = "received"
STATUS_AWAITING_APPROVAL = "awaiting_approval"
STATUS_RESOLVED = "resolved"
STATUS_REASSIGNED = "reassigned"
STATUS_ESCALATED = "escalated"
STATUS_REJECTED = "closed_no_action"

# 处置类型
DISPOSITION_AUTO_RESOLVE = "auto_resolve"
DISPOSITION_REASSIGN = "reassign"
DISPOSITION_ESCALATE = "escalate"


def _now() -> str:
    """UTC ISO 时间戳（统一口径，便于审计）。"""
    return datetime.now(timezone.utc).isoformat()


@dataclass(frozen=True)
class Ticket:
    """一张进来的工单（来自 mock 邮件/表单）。"""
    subject: str
    body: str
    sender: str = "unknown@example.com"
    channel: str = "email"          # email | form
    language: str = "en"            # 起步只做单语言
    created_at: str = field(default_factory=_now)

    @property
    def text(self) -> str:
        """供分类/检索使用的合并文本。"""
        return f"{self.subject}\n\n{self.body}".strip()


@dataclass(frozen=True)
class Classification:
    """LLM 分类 + 定优先级的结果。"""
    category: str
    priority: str                   # P1..P4
    confidence: float
    rationale: str
    source: str = "llm"


@dataclass(frozen=True)
class RetrievedChunk:
    """RAG 检索回来的一段 KB 文本。"""
    doc_id: str                     # 来源文件名（不含扩展名），如 "vpn-access"
    chunk_id: str                   # "<doc_id>#<序号>"
    text: str
    score: float                    # 余弦相似度（越大越相关）


@dataclass(frozen=True)
class Draft:
    """LLM 生成的回复草稿 + 处置建议。"""
    reply_text: str
    disposition: str                # auto_resolve | reassign | escalate
    target_team: str | None         # reassign 时填写转派团队
    cited_chunk_ids: list[str]      # 草稿引用了哪些 KB 片段（faithfulness 依据）
    source: str = "llm"


@dataclass(frozen=True)
class ActionResult:
    """执行节点（mock）的结果。"""
    action: str                     # close | reassign | escalate
    status: str                     # ok | skipped
    detail: str
    executed_at: str = field(default_factory=_now)
    source: str = "mock"            # 永远是 mock —— 红线：不碰真实系统


@dataclass(frozen=True)
class LogEntry:
    """全程审计日志的一条记录（每个节点产出一条）。"""
    ticket_id: int
    node: str                       # classify | retrieve | draft | execute | gate
    input_summary: str
    output_summary: str
    timestamp: str = field(default_factory=_now)
