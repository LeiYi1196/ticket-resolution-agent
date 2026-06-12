# Ticket-to-Resolution Agent

An agent that takes an IT support ticket from **"just arrived"** to a **ready-to-send reply
plus a disposition decision** — then stops and waits for a human to approve before anything is
executed. It combines four things most "I called an LLM" demos show in isolation:

- **Agent orchestration** — a small, explicit state machine (classify → retrieve → draft → gate → execute), not a black-box framework.
- **RAG** — the reply is grounded in an internal knowledge base (chunk → embed → vector search), never free-associated.
- **Human-in-the-loop** — a *real* approval gate: the pipeline persists and halts; approve/reject is a separate call. No action happens without a human.
- **Streaming** — the draft streams back token-by-token over SSE, with progress events.

> **The point isn't "an LLM wrote a reply."** It's that the LLM's authority is **bounded**:
> it classifies and drafts, but **every side effect is mocked and gated behind a human**, and
> every reply is **measured for faithfulness to the retrieved KB**. Knowing where to put the
> guardrails is the skill.

---

## Before / after

| | Human-only triage | With this agent |
|---|---|---|
| Read ticket, decide category + priority | ~2–5 min | seconds |
| Find the right runbook, draft a reply | ~8–10 min | seconds (streamed) |
| Human effort | write everything | **read + click approve** |

The agent does **not** remove the human — it removes the typing. A first-line engineer goes from
*authoring* every reply to *approving or editing* a grounded draft.

---

## Architecture

```
  ticket (mock email/form)
         │
         ▼
  ┌─────────────┐   classify.py — tool-forced LLM call → {category, priority}
  │  classify   │   (Claude must return a structured tool result, never free text)
  └─────────────┘
         │
         ▼
  ┌─────────────┐   retrieve.py — embed ticket → vector search top-k
  │  retrieve   │   kb/: chunk → embed (sentence-transformers) → VectorStore
  └─────────────┘            InMemoryStore (default) │ PgVectorStore (prod)
         │
         ▼
  ┌─────────────┐   draft.py — reply grounded ONLY in retrieved chunks
  │   draft     │   + disposition (auto_resolve | reassign | escalate)
  └─────────────┘   streams over SSE (messages.stream)
         │
         ▼
  ╔═════════════╗   ← pipeline persists state and STOPS here.
  ║  HUMAN GATE ║     Nothing is executed. approve / reject is a separate call.
  ╚═════════════╝
         │ approve
         ▼
  ┌─────────────┐   execute.py → mock_actions.py
  │   execute   │   close_ticket / reassign_ticket / escalate_ticket
  └─────────────┘   *** RED LINE: never touches a real ticketing/email system ***
         │
         ▼
   resolved / reassigned / escalated     + full audit_log of every node
```

**Key design decisions**
- **The LLM never executes anything.** It produces a classification and a draft; `execute` only
  runs *after* a human approves, and even then only calls `mock_actions` — see the red line in
  [`ticket_agent/__init__.py`](ticket_agent/__init__.py) and [`mock_actions.py`](ticket_agent/mock_actions.py).
- **Classification is tool-forced** (`tool_choice` locks a single `classify_ticket` tool), so the
  output is structured by construction — the same "LLM as function dispatcher, not text generator"
  pattern, applied to triage.
- **The vector store is an abstraction.** `InMemoryStore` (numpy cosine) is the default so the whole
  RAG path runs in tests with zero infra; `PgVectorStore` (real Postgres + pgvector) is a drop-in
  swap via `VECTOR_BACKEND=pgvector`. Retrieval behaviour is identical.
- **Drafts are constrained to the retrieved context**, and W4's eval **measures** that with an
  LLM-as-judge faithfulness score — correctness is a number, not a claim.

---

## Quick look

`python -m ticket_agent.eval` after ingesting the KB:

```
=== Ticket-to-Resolution Eval Scorecard ===
Labeled tickets   20

── Classification ──────────────────────────────────────
  Category accuracy    95.0%
  Priority exact       80.0%
  Priority within ±1   100.0%
  Misclassified:
    - billing→software_install (Question about my software subscription)

── Draft faithfulness (n=6) ──────────────────────
  Mean faithfulness    92.0%   (claims supported by retrieved KB)
────────────────────────────────────────────────────────
```

A streamed run (`POST /tickets/stream`) over SSE:

```
event: status
data: {"stage": "classified", "ticket_id": 1, "category": "network_vpn", "priority": "P1"}

event: status
data: {"stage": "retrieved", "chunks": 4, "chunk_ids": ["vpn-access#0", "vpn-access#1", ...]}

event: token
data: {"text": "Hi Daniel, this looks like a gateway-side outage rather than "}
event: token
data: {"text": "a problem on your machine. I'm routing this to the networking team..."}

event: done
data: {"ticket_id": 1, "status": "awaiting_approval", "disposition": "reassign", "target_team": "networking"}
```

---

## Run it

```bash
pip install -r requirements.txt
cp .env.example .env          # add ANTHROPIC_API_KEY

# 1) build the knowledge-base index (chunk → embed → vector store)
python -m ticket_agent.kb.ingest

# 2a) CLI demo: run one ticket to the gate, approve interactively, see the audit log
python -m ticket_agent.cli --ticket data/tickets/inbox/vpn-cant-connect.json

# 2b) HTTP demo
uvicorn ticket_agent.app:app --reload
curl -s -X POST localhost:8000/kb/ingest
curl -s -X POST localhost:8000/tickets -H 'content-type: application/json' \
  -d '{"subject":"Cant connect to VPN","body":"GlobalProtect failed after I changed my password"}'
curl -N -X POST localhost:8000/tickets/stream -H 'content-type: application/json' \
  -d '{"subject":"Battery swelling","body":"My laptop is bulging and hot"}'   # SSE
curl -s -X POST localhost:8000/tickets/1/approve -H 'content-type: application/json' -d '{}'

# 3) evaluate
python -m ticket_agent.eval

# tests — fully offline, no API key, no model download (FakeEmbedder + monkeypatched Claude)
pytest
```

### Production vector store (optional)

```bash
docker-compose up -d
export VECTOR_BACKEND=pgvector
export DATABASE_URL=postgresql://ticket:ticket@localhost:5432/ticket
python -m ticket_agent.kb.ingest        # same code path, now backed by pgvector
```

---

## Module map

| Module | Role |
|---|---|
| `nodes/classify.py` | Tool-forced LLM classification + priority |
| `nodes/retrieve.py` | Embed ticket → vector search top-k (RAG) |
| `nodes/draft.py` | Grounded reply + disposition; non-stream (structured) and SSE-stream paths |
| `nodes/execute.py` | Dispatch the approved disposition to a mock action |
| `kb/chunk.py` · `kb/embed.py` · `kb/vectorstore.py` · `kb/ingest.py` | RAG pipeline; `VectorStore` protocol with in-memory + pgvector backends |
| `pipeline.py` | Orchestrator: `run_to_gate` / `approve` / `reject` — the human gate |
| `mock_actions.py` | The only side-effect surface; **never** calls a real system (red line) |
| `store.py` | SQLite: tickets + `audit_log`; `session_scope` dependency |
| `app.py` | FastAPI routes incl. SSE; 503 (not 500) when the API key is missing |
| `cli.py` | Interactive CLI demo |
| `eval.py` | Classification accuracy + faithfulness scorecard |

## Scope (deliberately locked)

Mock data sources, no UI (CLI + curl), single-language tickets. The interesting parts are the
orchestration, the grounding, the gate, and the measurement — not a front-end.

## License

MIT — see [LICENSE](LICENSE). Knowledge base and tickets under `data/` are fictional.
