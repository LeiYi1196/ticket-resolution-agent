"""端到端评测：分类准确率 + 草稿 faithfulness.

- 分类：对 eval/labeled_tickets.jsonl 跑 classify，算 category 精确率、priority 精确/±1 准确率。
- faithfulness：对一个子集跑 retrieve + draft，再用 LLM-as-judge 判「草稿里每条断言是否
  都被检索到的 CONTEXT 支持」，给 0–1 分。判官与 embedder/store 可注入，便于离线测试。

用法：`python -m ticket_agent.kb.ingest && python -m ticket_agent.eval`
"""

from __future__ import annotations

import json
from pathlib import Path

from ticket_agent.config import judge_model
from ticket_agent.llm import get_client
from ticket_agent.models import Draft, RetrievedChunk, Ticket
from ticket_agent.nodes.classify import classify
from ticket_agent.nodes.draft import draft as draft_node
from ticket_agent.nodes.retrieve import retrieve

ROOT = Path(__file__).resolve().parent.parent
LABELED = ROOT / "eval" / "labeled_tickets.jsonl"

_PRIORITY_RANK = {"P1": 1, "P2": 2, "P3": 3, "P4": 4}
_JUDGE_TOOL = "score_faithfulness"


def load_labeled(path: Path | None = None) -> list[dict]:
    path = path or LABELED
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


# ── 分类评测 ────────────────────────────────────────────

def classification_scores(records: list[dict], client=None) -> dict:
    """逐条分类并与 gold 对比。"""
    client = client or get_client()
    n = len(records)
    cat_ok = pri_exact = pri_within1 = 0
    confusions: list[str] = []

    for rec in records:
        ticket = Ticket(subject=rec["subject"], body=rec["body"])
        pred = classify(ticket, client=client)
        if pred.category == rec["category"]:
            cat_ok += 1
        else:
            confusions.append(f"{rec['category']}→{pred.category} ({rec['subject'][:32]})")
        if pred.priority == rec["priority"]:
            pri_exact += 1
        if abs(_PRIORITY_RANK.get(pred.priority, 9) - _PRIORITY_RANK.get(rec["priority"], 0)) <= 1:
            pri_within1 += 1

    return {
        "n": n,
        "category_accuracy": cat_ok / n if n else 0.0,
        "priority_exact": pri_exact / n if n else 0.0,
        "priority_within1": pri_within1 / n if n else 0.0,
        "confusions": confusions,
    }


# ── faithfulness 评测 ────────────────────────────────────

def _judge_tool() -> dict:
    return {
        "name": _JUDGE_TOOL,
        "description": "Judge whether a drafted reply is faithful to the provided context.",
        "input_schema": {
            "type": "object",
            "properties": {
                "score": {"type": "number", "description": "0.0–1.0; 1.0 = every claim is supported by CONTEXT."},
                "unsupported_claims": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["score"],
        },
    }


def judge_faithfulness(reply_text: str, chunks: list[RetrievedChunk], client=None) -> float:
    """LLM-as-judge：草稿对 CONTEXT 的忠实度（0–1）。"""
    client = client or get_client()
    context = "\n\n".join(f"[{c.chunk_id}] {c.text}" for c in chunks) or "(no context)"
    response = client.messages.create(
        model=judge_model(),
        max_tokens=512,
        system=("You are a strict evaluator. Decide whether EVERY factual claim, step, URL, and SLA in "
                "the REPLY is supported by the CONTEXT. Generic courtesy phrases are fine. Call the "
                "score_faithfulness tool."),
        tools=[_judge_tool()],
        tool_choice={"type": "tool", "name": _JUDGE_TOOL},
        messages=[{"role": "user", "content": f"CONTEXT:\n{context}\n\nREPLY:\n{reply_text}"}],
    )
    for block in response.content:
        if getattr(block, "type", None) == "tool_use" and block.name == _JUDGE_TOOL:
            return float(block.input.get("score", 0.0))
    return 0.0


def faithfulness_scores(records: list[dict], client=None, judge=None,
                        embedder=None, store=None, limit: int = 6) -> dict:
    """对子集跑 retrieve + draft，再判忠实度。"""
    client = client or get_client()
    judge = judge or judge_faithfulness
    subset = records[:limit]
    scores: list[float] = []
    for rec in subset:
        ticket = Ticket(subject=rec["subject"], body=rec["body"])
        chunks = retrieve(ticket, embedder=embedder, store=store)
        d: Draft = draft_node(ticket, chunks, client=client)
        scores.append(judge(d.reply_text, chunks, client=client))
    return {
        "n": len(subset),
        "mean_faithfulness": sum(scores) / len(scores) if scores else 0.0,
        "scores": scores,
    }


# ── 报告 ────────────────────────────────────────────────

def format_scorecard(cls: dict, faith: dict) -> str:
    lines = [
        "=== Ticket-to-Resolution Eval Scorecard ===",
        f"Labeled tickets   {cls['n']}",
        "",
        "── Classification ──────────────────────────────────────",
        f"  Category accuracy   {cls['category_accuracy']*100:5.1f}%",
        f"  Priority exact      {cls['priority_exact']*100:5.1f}%",
        f"  Priority within ±1  {cls['priority_within1']*100:5.1f}%",
    ]
    if cls["confusions"]:
        lines.append("  Misclassified:")
        lines += [f"    - {c}" for c in cls["confusions"]]
    lines += [
        "",
        f"── Draft faithfulness (n={faith['n']}) ──────────────────────",
        f"  Mean faithfulness   {faith['mean_faithfulness']*100:5.1f}%   "
        "(claims supported by retrieved KB)",
        "────────────────────────────────────────────────────────",
    ]
    return "\n".join(lines)


def main() -> None:
    records = load_labeled()
    cls = classification_scores(records)
    faith = faithfulness_scores(records)
    print(format_scorecard(cls, faith))


if __name__ == "__main__":
    main()
