"""草稿生成节点：工单 + 检索到的 KB 片段 → 回复草稿 + 处置建议.

两条路径：
- `draft()`：非流式，tool-forced `submit_draft`，返回结构化 Draft。pipeline 与测试用它（事实来源）。
- `stream_draft()`：流式，`client.messages.stream()` 逐 token 吐回复正文（SSE demo），
  正文后跟一个 `<<<META>>>` 分隔符 + JSON 尾巴携带处置信息；流结束后解析尾巴拿到 Draft。

faithfulness 约束：草稿只能使用 CONTEXT 里出现的事实；KB 没覆盖就转派/升级，不许编造步骤。
"""

from __future__ import annotations

import json
from typing import Iterator

from ticket_agent.config import draft_model, load_settings
from ticket_agent.llm import get_client
from ticket_agent.models import (
    DISPOSITION_AUTO_RESOLVE,
    DISPOSITION_ESCALATE,
    DISPOSITION_REASSIGN,
    Draft,
    RetrievedChunk,
    Ticket,
)

_META_MARKER = "<<<META>>>"
_SUBMIT_TOOL_NAME = "submit_draft"


def _context_block(chunks: list[RetrievedChunk]) -> str:
    """把检索片段拼成带 chunk_id 标注的 CONTEXT，便于引用与 faithfulness 核查。"""
    if not chunks:
        return "(no relevant knowledge base articles were found)"
    return "\n\n".join(f"[{c.chunk_id}]\n{c.text}" for c in chunks)


def _system_prompt() -> str:
    cfg = load_settings()["classification"]
    teams = ", ".join(cfg["teams"])
    return (
        "You are an IT service-desk agent drafting a reply to an end user.\n"
        "STRICT RULES:\n"
        "1. Use ONLY facts and steps present in the CONTEXT. Do NOT invent procedures, URLs, "
        "group names, or SLAs that are not in the CONTEXT.\n"
        "2. If the CONTEXT does not fully resolve the issue, do not guess — recommend reassigning "
        "to the right team or escalating.\n"
        "3. Decide a disposition: "
        f"'{DISPOSITION_AUTO_RESOLVE}' (the reply fully resolves it), "
        f"'{DISPOSITION_REASSIGN}' (needs a specialist team), or "
        f"'{DISPOSITION_ESCALATE}' (needs human L2 / security judgement).\n"
        f"4. If reassigning, target_team must be one of: {teams}.\n"
        "5. Keep the reply concise, friendly, and actionable."
    )


def _user_prompt(ticket: Ticket, chunks: list[RetrievedChunk]) -> str:
    return (
        f"TICKET SUBJECT: {ticket.subject}\n"
        f"TICKET BODY:\n{ticket.body}\n\n"
        f"CONTEXT (knowledge base excerpts, cite by id):\n{_context_block(chunks)}"
    )


def _build_submit_tool() -> dict:
    cfg = load_settings()["classification"]
    return {
        "name": _SUBMIT_TOOL_NAME,
        "description": "Submit the drafted reply and disposition for this ticket.",
        "input_schema": {
            "type": "object",
            "properties": {
                "reply_text": {"type": "string", "description": "The customer-facing reply."},
                "disposition": {"type": "string", "enum": cfg["dispositions"]},
                "target_team": {
                    "type": ["string", "null"],
                    "enum": cfg["teams"] + [None],
                    "description": "Required when disposition is reassign; otherwise null.",
                },
                "cited_chunk_ids": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Which CONTEXT chunk ids the reply relied on.",
                },
            },
            "required": ["reply_text", "disposition", "cited_chunk_ids"],
        },
    }


def draft(ticket: Ticket, chunks: list[RetrievedChunk], client=None) -> Draft:
    """非流式：tool-forced 结构化草稿（pipeline / 测试用）。"""
    client = client or get_client()
    response = client.messages.create(
        model=draft_model(),
        max_tokens=load_settings()["llm"]["max_tokens"],
        system=_system_prompt(),
        tools=[_build_submit_tool()],
        tool_choice={"type": "tool", "name": _SUBMIT_TOOL_NAME},
        messages=[{"role": "user", "content": _user_prompt(ticket, chunks)}],
    )
    for block in response.content:
        if getattr(block, "type", None) == "tool_use" and block.name == _SUBMIT_TOOL_NAME:
            data = block.input
            return Draft(
                reply_text=str(data["reply_text"]),
                disposition=str(data["disposition"]),
                target_team=data.get("target_team"),
                cited_chunk_ids=list(data.get("cited_chunk_ids", [])),
            )
    raise RuntimeError("draft: model did not return a submit_draft tool call")


# ── 流式路径（SSE） ────────────────────────────────────────

def _stream_system_prompt() -> str:
    """流式版系统提示：正文后用 <<<META>>> 分隔，再跟处置 JSON。"""
    return (
        _system_prompt()
        + "\n\nOUTPUT FORMAT: First write the customer-facing reply as plain text. "
        f"Then on a new line write exactly {_META_MARKER} and after it a single-line JSON object: "
        '{"disposition": "...", "target_team": null, "cited_chunk_ids": ["..."]}.'
    )


def stream_draft(ticket: Ticket, chunks: list[RetrievedChunk], client=None) -> Iterator[dict]:
    """流式：逐 token 吐回复正文，最后产出完整 Draft。

    yields:
      {"type": "token", "text": <增量>}   —— 仅回复正文，遇到 META 分隔符即停止外吐
      {"type": "draft", "draft": Draft}    —— 流结束，解析尾巴后的最终结果
    """
    client = client or get_client()
    full = ""        # 模型至今输出的全部文本
    emitted = 0      # 已对外 yield 的可见正文长度
    marker_len = len(_META_MARKER)

    with client.messages.stream(
        model=draft_model(),
        max_tokens=load_settings()["llm"]["max_tokens"],
        system=_stream_system_prompt(),
        messages=[{"role": "user", "content": _user_prompt(ticket, chunks)}],
    ) as stream:
        for delta in stream.text_stream:
            full += delta
            marker_pos = full.find(_META_MARKER)
            # 可见正文：到 marker 为止（未出现则留出 marker 长度的安全尾，防止吐出半个 marker）
            visible_end = marker_pos if marker_pos != -1 else max(0, len(full) - marker_len)
            if visible_end > emitted:
                yield {"type": "token", "text": full[emitted:visible_end]}
                emitted = visible_end

    # 收尾：拆出正文与 META JSON
    reply_text, _, meta_json = full.partition(_META_MARKER)
    # marker 未出现时上面留的安全尾还没吐 —— 补吐
    if _META_MARKER not in full and len(full) > emitted:
        yield {"type": "token", "text": full[emitted:]}

    yield {"type": "draft", "draft": _parse_meta(reply_text.strip(), meta_json)}


def _parse_meta(reply_text: str, meta_json: str) -> Draft:
    """解析 META JSON 尾巴；解析失败兜底为 escalate（宁可交给人，不乱关单）。"""
    try:
        meta = json.loads(meta_json.strip())
        disposition = str(meta.get("disposition", DISPOSITION_ESCALATE))
        target_team = meta.get("target_team")
        cited = list(meta.get("cited_chunk_ids", []))
    except (json.JSONDecodeError, AttributeError):
        disposition, target_team, cited = DISPOSITION_ESCALATE, None, []
    return Draft(
        reply_text=reply_text,
        disposition=disposition,
        target_team=target_team,
        cited_chunk_ids=cited,
    )
