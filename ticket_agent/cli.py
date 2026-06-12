"""命令行 demo：把一张工单跑到人审 gate，交互式审批，再执行并打印审计日志.

用法：
    python -m ticket_agent.kb.ingest                     # 先建 KB 索引
    python -m ticket_agent.cli --ticket data/tickets/inbox/vpn-cant-connect.json
    python -m ticket_agent.cli --ticket <file> --auto-approve   # 非交互，直接批准
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from ticket_agent import pipeline, store
from ticket_agent.models import Ticket


def _load_ticket(path: Path) -> Ticket:
    data = json.loads(path.read_text(encoding="utf-8"))
    return Ticket(
        subject=data["subject"],
        body=data["body"],
        sender=data.get("sender", "unknown@example.com"),
        channel=data.get("channel", "form"),
    )


def _print_section(title: str) -> None:
    print(f"\n{'─' * 4} {title} {'─' * (52 - len(title))}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Ticket-to-Resolution Agent CLI demo")
    parser.add_argument("--ticket", required=True, help="path to a ticket JSON file")
    parser.add_argument("--auto-approve", action="store_true", help="approve without prompting")
    args = parser.parse_args(argv)

    ticket = _load_ticket(Path(args.ticket))

    session = store.get_session()
    try:
        print(f"\n=== Ticket-to-Resolution Agent ===")
        print(f"From   : {ticket.sender}")
        print(f"Subject: {ticket.subject}")

        # 跑到人审 gate
        try:
            tid = pipeline.run_to_gate(session, ticket)
        except RuntimeError as exc:
            print(f"\n[config error] {exc}", file=sys.stderr)
            return 2
        session.commit()

        row = store.get_ticket(session, tid)
        _print_section("Classification")
        print(f"category : {row.category}")
        print(f"priority : {row.priority}  (confidence {row.confidence:.2f})")
        print(f"rationale: {row.rationale}")

        _print_section("Draft reply (awaiting approval)")
        print(row.draft_reply)
        print(f"\ndisposition: {row.disposition}" + (f" → {row.target_team}" if row.target_team else ""))
        cited = json.loads(row.cited_chunk_ids) if row.cited_chunk_ids else []
        print(f"cited KB   : {', '.join(cited) or '(none)'}")

        # 人审 gate
        _print_section("Human approval gate")
        if args.auto_approve:
            choice = "a"
            print("--auto-approve → approving.")
        else:
            choice = input("[a]pprove  [e]dit reply  [r]eject ? ").strip().lower()[:1] or "r"

        if choice == "a":
            result = pipeline.approve(session, tid)
        elif choice == "e":
            edited = input("Enter the edited reply, then Enter:\n")
            result = pipeline.approve(session, tid, edited_reply=edited)
        else:
            pipeline.reject(session, tid, note="rejected via CLI")
            result = None
        session.commit()

        _print_section("Execution (mock)")
        if result is None:
            print("Rejected — no action taken.")
        else:
            print(f"{result.action}: {result.status} — {result.detail}")

        _print_section("Audit log")
        for log in store.get_ticket(session, tid).logs:
            print(f"  {log.node:<9} {log.output_summary}")
        print(f"\nfinal status: {store.get_ticket(session, tid).status}\n")
        return 0
    finally:
        session.close()


if __name__ == "__main__":
    raise SystemExit(main())
