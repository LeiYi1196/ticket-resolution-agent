"""分类 + 定优先级节点.

复用 car-sales-dashboard 的「LLM 当函数分发器」思路，但这里强制一次结构化输出：
tool_choice 锁定单个 `classify_ticket` 工具，让模型必须按 schema 返回
{category, priority, confidence, rationale}，避免自由文本解析的不稳定。
"""

from __future__ import annotations

from ticket_agent.config import classify_model, load_settings
from ticket_agent.llm import get_client
from ticket_agent.models import Classification, Ticket

_CLASSIFY_TOOL_NAME = "classify_ticket"


def _build_tool() -> dict:
    """按 settings 里的 categories/priorities 动态生成工具 schema（单一事实来源）。"""
    cfg = load_settings()["classification"]
    return {
        "name": _CLASSIFY_TOOL_NAME,
        "description": "Record the classification and priority of an IT support ticket.",
        "input_schema": {
            "type": "object",
            "properties": {
                "category": {
                    "type": "string",
                    "enum": cfg["categories"],
                    "description": "The single best-fit category for this ticket.",
                },
                "priority": {
                    "type": "string",
                    "enum": cfg["priorities"],
                    "description": "P1 = outage/security incident/broad impact; P2 = one person blocked; "
                                   "P3 = routine request with a workaround; P4 = low impact / info only.",
                },
                "confidence": {
                    "type": "number",
                    "description": "Confidence 0.0–1.0 in the category choice.",
                },
                "rationale": {
                    "type": "string",
                    "description": "One sentence justifying the category and priority.",
                },
            },
            "required": ["category", "priority", "confidence", "rationale"],
        },
    }


_SYSTEM = (
    "You are an IT service-desk triage assistant. Classify the incoming ticket and assign a "
    "priority. Be decisive. A whole team or business outage, or any confirmed/suspected security "
    "compromise, is P1. Always call the classify_ticket tool — never answer in free text."
)


def classify(ticket: Ticket, client=None) -> Classification:
    """对一张工单做分类 + 定优先级。"""
    client = client or get_client()
    tool = _build_tool()

    response = client.messages.create(
        model=classify_model(),
        max_tokens=512,
        system=_SYSTEM,
        tools=[tool],
        # 强制必须调用这个工具 → 拿到结构化结果
        tool_choice={"type": "tool", "name": _CLASSIFY_TOOL_NAME},
        messages=[{"role": "user", "content": ticket.text}],
    )

    # 取出 tool_use block 的 input
    for block in response.content:
        if getattr(block, "type", None) == "tool_use" and block.name == _CLASSIFY_TOOL_NAME:
            data = block.input
            return Classification(
                category=str(data["category"]),
                priority=str(data["priority"]),
                confidence=float(data.get("confidence", 0.0)),
                rationale=str(data.get("rationale", "")),
            )

    raise RuntimeError("classify: model did not return a classify_ticket tool call")
