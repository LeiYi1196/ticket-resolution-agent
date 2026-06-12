# Ticket-to-Resolution Agent — 项目精读与面试准备指南
# Project Deep-Dive & Interview Preparation Guide

> 本文件双语编写：**上半**是中文深度解析，**下半**是英文面试问答。
> 每个模拟场景完整走一遍系统，帮你在面试时信手拈来。

---

## 目录 / Contents

1. [为什么做这个项目](#1-为什么做这个项目)
2. [架构全景速查](#2-架构全景速查)
3. [六个核心模块精读](#3-六个核心模块精读)
4. [模拟工作场景](#4-模拟工作场景-四个完整案例)
5. [面试问答（英文）](#5-interview-qa)
6. [现场 Demo 脚本](#6-现场-demo-脚本)
7. [数字结论快查](#7-数字结论快查)

---

## 1. 为什么做这个项目

**背景（30 秒版）**
原来 IT 服务台第一线工程师每张工单要：读工单（1 min）→ 判类别和优先级（2–3 min）→ 找对应 runbook（3–5 min）→ 写回复（5–8 min）= 平均 10–15 分钟/张。量一大，质量不稳定，工程师疲于打字。

**这个 agent 做的事**：把前三步自动化，让工程师从"作者"变成"审稿人"——看一眼草稿，点 approve 或改一两句。

**为什么这个项目比单纯的 RAG bot 故事强**
| 问题 | 简单 RAG bot | 这个项目 |
|------|-------------|---------|
| LLM 能自主执行吗？ | 是，无约束 | 否，所有动作都在人审 gate 之后 |
| 回答准不准有测量吗？ | 没有 | 有，eval.py 出 faithfulness 分 |
| 可以流式演示吗？ | 通常不行 | SSE streaming，curl -N 可见 token |
| 会搞乱真实系统吗？ | 不确定 | 代码层红线：mock_actions.py 只打日志 |

---

## 2. 架构全景速查

```
HTTP POST /tickets
        │
        ▼
┌──────────────┐  classify.py
│   classify   │  tool_choice 锁定 classify_ticket 工具
│              │  → {category, priority, confidence, rationale}
└──────────────┘
        │
        ▼
┌──────────────┐  retrieve.py
│   retrieve   │  ticket.text → embed → vectorstore.search(top_k=4)
│              │  → list[RetrievedChunk]（附 doc_id / chunk_id / score）
└──────────────┘
        │
        ▼
┌──────────────┐  draft.py
│    draft     │  chunks 注入 CONTEXT；STRICT RULES 约束只用 CONTEXT 里的事实
│              │  非流式：tool-forced submit_draft → Draft dataclass
│              │  流式：messages.stream → token yield + <<<META>>> 尾巴
└──────────────┘
        │
        ▼
╔══════════════╗  ← pipeline.run_to_gate() 在这里落盘并返回
║  HUMAN GATE  ║    status = awaiting_approval，什么都不执行
╚══════════════╝
        │ POST /tickets/{id}/approve
        ▼
┌──────────────┐  mock_actions.py
│   execute    │  close / reassign / escalate → ActionResult(source="mock")
│              │  *** 红线：不碰任何真实系统 ***
└──────────────┘
        │
        ▼
  SQLite audit_log（每个节点一条 LogEntry）
```

**关键数据流**
```
Ticket(subject, body)
  → Classification(category, priority, confidence, rationale, source="llm")
  → list[RetrievedChunk](doc_id, chunk_id, text, score)
  → Draft(reply_text, disposition, target_team, cited_chunk_ids, source="llm")
  → [human gate]
  → ActionResult(action, status, detail, source="mock")
```

---

## 3. 六个核心模块精读

### 3.1 `nodes/classify.py` — 分类节点

**核心思路**：tool_choice 强制结构化输出，不靠解析自由文本。

```python
response = client.messages.create(
    model=classify_model(),
    tools=[tool],
    tool_choice={"type": "tool", "name": "classify_ticket"},  # 锁死必须调这个
    messages=[{"role": "user", "content": ticket.text}],
)
```

**为什么不用 response.text？**
自由文本的格式在不同工单下会漂移（有时是 JSON，有时是 markdown，有时是句子）。`tool_choice` 把输出格式固定在 Anthropic API 层面，代码里直接拿 `block.input["category"]`，不需要正则或 eval。

**tool schema 从哪来？**
`_build_tool()` 函数每次从 `config/settings.yaml` 读 categories/priorities，**不硬编码**。加一个新类别只改 yaml，分类节点自动更新 schema。

**输出**
```python
Classification(
    category="network_vpn",
    priority="P2",
    confidence=0.95,
    rationale="User reports GlobalProtect failure after password change — classic credential cache issue.",
    source="llm"
)
```

---

### 3.2 `kb/` — RAG 三件套

**chunk.py**：按段落切分，达到 400 token 就 flush，保留 60 个词的重叠窗口。重叠保证跨段的 runbook 步骤不被切断。

**embed.py**：`Embedder` Protocol，两个实现：
- `SentenceTransformerEmbedder`：`all-MiniLM-L6-v2`，384 维，本地运行，无 API key。懒加载（第一次 embed 时才下载模型）。
- `FakeEmbedder(dim=512)`：确定性 hash bag-of-words，测试专用。dim=512 是调优后的值——64 维时 hash 碰撞太多，vpn 查询拿不到 vpn runbook。

**vectorstore.py**：`VectorStore` Protocol，两个实现：
```
InMemoryStore
  ├── add()：入库时 L2 归一化 → np.vstack 堆进矩阵
  ├── search()：q 归一化 → matrix @ q → argsort → top-k
  └── save() / load()：npz + json，跨进程（ingest 落盘，uvicorn 启动时 load）

PgVectorStore
  ├── 使用 pgvector 的 <=> 余弦距离算子
  └── 接口与 InMemoryStore 完全一致（同一 Protocol）
```

**面试点**：为什么抽象 VectorStore？
> 让整个 RAG 检索路径在测试里零基础设施运行，同时保留切到 pgvector 的能力。相同的 `retrieve()` 调用，不改一行，只换 `VECTOR_BACKEND=pgvector` 环境变量。

---

### 3.3 `nodes/draft.py` — 草稿节点

**faithfulness 约束**：系统提示第一条规则是 `Use ONLY facts and steps present in the CONTEXT. Do NOT invent procedures, URLs, group names, or SLAs that are not in the CONTEXT.` KB 没覆盖的问题不猜——直接建议转派或升级。

**两条路径，同一个 prompt 核**：

| 路径 | 触发 | 机制 | 用途 |
|------|------|------|------|
| `draft()` | `/tickets` POST | tool_choice → submit_draft → Draft dataclass | pipeline / 测试 |
| `stream_draft()` | `/tickets/stream` | `messages.stream` + `<<<META>>>` 分隔 | SSE 演示 |

**`<<<META>>>` 的设计**

流式路径的挑战：token 是逐个到来的，但结构化处置信息（disposition/team/cited_ids）在末尾。解法：
```
[可见回复正文 tokens] \n<<<META>>>\n {"disposition": "reassign", "target_team": "networking", ...}
```
`stream_draft()` 内部缓存 `full`，维护 `emitted` 指针，每次 delta 只把 `full[:marker_pos]` 里未吐出的部分 yield 给调用方。marker 永远不会出现在 SSE token 流里。

---

### 3.4 `pipeline.py` — 编排器

**状态机**（落盘到 SQLite）：
```
received → classified → retrieved → drafted → awaiting_approval
    ├─ approved → executing → resolved | reassigned | escalated
    └─ rejected → closed_no_action
```

**run_to_gate() 为什么返回而不是阻塞？**
如果 gate 是 `input()` 调用，HTTP 请求会挂住，无法做两个独立 curl。把状态持久化到 SQLite，第一个请求返回 `awaiting_approval`，第二个请求 `POST /tickets/1/approve` 读取状态继续执行。测试里也能干净地测每个状态转换。

**approve() 的状态检查**：
```python
if row.status != STATUS_AWAITING_APPROVAL:
    raise ValueError(f"ticket {ticket_id} is '{row.status}', not awaiting approval")
```
双重 approve 会抛错，不会重复执行。这个在 `test_pipeline.py:test_double_approve_raises` 有覆盖。

---

### 3.5 `app.py` — FastAPI 路由

**SSE 路由的特殊处理**：
```python
@app.post("/tickets/stream")
async def stream_ticket(body: _TicketIn, request: Request):
    session = store.get_session()   # 手动管理，不走 DI
    def gen():
        try:
            for event in _stream_pipeline(session, body):
                yield event
        finally:
            session.close()
    return StreamingResponse(gen(), media_type="text/event-stream")
```
为什么不用 `session_scope` DI？generator 跨越 HTTP response 生命周期——DI 的 generator 在 response 返回时就会 close，但 SSE 还在继续 yield。所以 SSE 路由手动管理 session。

**503 vs 500**：缺 `ANTHROPIC_API_KEY` 时返回 `503 Service Unavailable`（配置问题，服务未就绪），不是 500（服务器崩溃）。前端可以据此显示"AI 功能暂不可用"而不是通用错误。

---

### 3.6 `eval.py` — 评测

**分类评测**：20 条标注样本，逐条 classify，算 category accuracy + priority exact/±1。

**faithfulness 评测（LLM-as-judge）**：
1. 对子集跑完整 retrieve + draft
2. 把 (reply_text, retrieved chunks) 送给 judge LLM
3. judge 的工具 schema 限制它只能输出 `{"score": 0-1, "unsupported_claims": [...]}`
4. judge 也是 tool-forced（避免自由文本解析不稳定）

**离线可测**：`judge` 参数可注入 stub，所以 `test_eval.py` 里跑整套 eval 不需要真 key。

---

## 4. 模拟工作场景（四个完整案例）

### 场景 A：VPN 失联（marco.devries@example.com）

**工单原文**
```
Subject: Can't connect to VPN since this morning
Body: I've been trying to connect to GlobalProtect all morning and it keeps saying
'connection failed'. I changed my Windows password yesterday. I'm working from home
and my internet is fine. I have a customer call at 2pm I need the VPN for.
```

**系统处理全过程**

**Step 1 — classify**
```
→ model 调用 classify_ticket 工具
← category: "network_vpn"
   priority: "P2"   (单人受阻 + 有 deadline，但不是全组停工)
   confidence: 0.94
   rationale: "Password change + GlobalProtect failure is a classic credential cache
               issue. Single user impact but time-sensitive customer call."
```

**Step 2 — retrieve**
```
query embedding: "Can't connect to VPN GlobalProtect connection failed password changed"
→ vectorstore.search(top_k=4)
← [vpn-access#0, score=0.87]  "Cannot connect / 'GlobalProtect connection failed'"
   [vpn-access#1, score=0.71]  "MFA prompt not arriving"
   [vpn-access#2, score=0.65]  "Escalation triggers"
   [password-reset#0, score=0.44]  (密码相关但权重低)
```

**Step 3 — draft（SSE 路径下的 token 流）**
```
event: status
data: {"stage": "classified", "ticket_id": 1, "category": "network_vpn", "priority": "P2"}

event: status
data: {"stage": "retrieved", "chunks": 4, "chunk_ids": ["vpn-access#0", ...]}

event: token
data: {"text": "Hi Marco,\n\nThis looks like a credential cache issue with GlobalProtect "}
event: token
data: {"text": "— a known behaviour when you change your Windows password.\n\nPlease try:\n"}
event: token
data: {"text": "1. Right-click the GlobalProtect tray icon → Disable, then Quit.\n"}
event: token
data: {"text": "2. Relaunch GlobalProtect and re-enter your **new** password when prompted.\n"}
event: token
data: {"text": "3. If the VPN portal vpn.corp.example.com doesn't load at all, "}
event: token
data: {"text": "that would indicate a gateway issue — please reply and we'll escalate.\n\n"}
event: token
data: {"text": "Given your 2pm call, if step 2 doesn't resolve it in 5 minutes, "}
event: token
data: {"text": "let us know immediately and we'll route to networking."}

event: done
data: {"ticket_id": 1, "status": "awaiting_approval", "disposition": "auto_resolve",
       "target_team": null}
```

**Step 4 — human gate**
工程师看到草稿，觉得准确：
```bash
curl -s -X POST localhost:8000/tickets/1/approve -H 'content-type: application/json' -d '{}'
← {"ticket_status": "resolved", "action": {"action": "close", "status": "ok",
    "source": "mock", "detail": "Ticket 1 closed: auto_resolve"}}
```

**审计日志（GET /tickets/1）**
```json
{
  "status": "resolved",
  "classification": {"category": "network_vpn", "priority": "P2"},
  "audit_log": [
    {"node": "classify",  "output_summary": "network_vpn / P2 (conf=0.94)"},
    {"node": "retrieve",  "output_summary": "top-4: vpn-access#0, vpn-access#1, ..."},
    {"node": "draft",     "output_summary": "disposition=auto_resolve team=None"},
    {"node": "gate",      "output_summary": "awaiting_approval"},
    {"node": "execute",   "output_summary": "close:ok → resolved"}
  ]
}
```

---

### 场景 B：疑似钓鱼邮件（ahmed.khan@example.com）

**工单原文**
```
Subject: Weird email asking me to verify my password
Body: I got an email that looks like it's from IT asking me to click a link and
'verify my mailbox password or it will be deleted in 24 hours'. The link goes to
some site that isn't our normal login. I didn't click it. Is this real?
```

**系统处理**

**classify**
```
← category: "account_security"
   priority: "P1"   (疑似社工/钓鱼 = 安全事件，自动 P1)
   confidence: 0.97
   rationale: "Classic phishing attempt targeting mailbox credentials. Potential
               security incident requires immediate security team review."
```

**retrieve**
```
← [account-security#0, score=0.91]  "Phishing and social engineering"
   [account-security#1, score=0.78]  "Compromised account response"
   [password-reset#0, score=0.42]    (低权重)
```

**draft**
```
reply_text: "Hi Ahmed, thank you for not clicking the link — that was exactly the
right call. This is a phishing attempt. Please forward the suspicious email
(as an attachment, not inline) to security@corp.example.com. Do not click any
links in it. The security team will investigate and determine if this is a
targeted campaign.

Your account has NOT been compromised as long as you did not enter your
credentials anywhere."

disposition: "reassign"
target_team: "security"
```

**工程师 review**：draft 完整引用了 account-security runbook 里的上报步骤，无需改动 → approve
```bash
← {"ticket_status": "reassigned", "action": {"action": "reassign:security", "status": "ok"}}
```

**面试要点**：这个场景展示了 faithfulness 约束的价值——模型不能凭空说"我们已经重置了你的密码"或"你的账号已安全"，因为这些事实不在 CONTEXT 里。

---

### 场景C：笔记本完全无法开机（sophie.bauer@example.com）

**工单原文**
```
Subject: Laptop completely dead, won't turn on
Body: My company laptop won't turn on at all this morning. No lights, nothing
when I press power. Charger light is on. Tried plugging directly into wall
without the dock. I have a presentation tomorrow morning.
```

**classify**
```
← category: "hardware"
   priority: "P2"   (单人受影响但明天有 presentation，升 P2 而非 P3)
   confidence: 0.91
```

**draft**
```
disposition: "reassign"
target_team: "hardware-support"

reply_text: "Hi Sophie, this sounds like it could be a battery or power circuit
issue. Since the charger light is on but there's no response from the laptop,
it's likely beyond remote troubleshooting. The hardware support team will be
in touch to arrange either a loan device or on-site diagnosis before your
presentation tomorrow."
```

**这个场景的面试价值**：disposition 是 `reassign` 而不是 `auto_resolve`，因为 KB（hardware-support.md）里对"完全无法开机"的处置是 "arrange hardware support"，模型没有在 CONTEXT 里找到可以自助解决的步骤，不猜，直接转派。

---

### 场景 D：人工修改草稿（展示 human-in-the-loop 真实价值）

**工单**：`{"subject": "Shared drive access request", "body": "I need access to the Marketing shared drive. My manager Sarah approved it verbally."}`

**系统草稿**
```
disposition: "reassign"
target_team: "identity"
reply_text: "Hi, to grant shared drive access we'll need a formal request from
your manager. Please ask Sarah to submit an access request via the IT portal
at portal.corp.example.com..."
```

**工程师知道 Sarah 上周已经走完了审批流程**，直接改 reply：
```bash
curl -s -X POST localhost:8000/tickets/5/approve \
  -H 'content-type: application/json' \
  -d '{"edited_reply": "Hi, Sarah confirmed your access request via email. The identity team will provision your access to the Marketing drive within 2 hours. No further action needed from you."}'
```

`approve()` 里的逻辑：
```python
if edited_reply is not None:
    store.save_draft(session, ticket_id, Draft(
        reply_text=edited_reply, disposition=d.disposition,
        target_team=d.target_team, cited_chunk_ids=d.cited_chunk_ids,
    ))
```
**最终 reply 是人改后的版本**，disposition 仍是 `reassign → identity`（路由不变，措辞变了）。这正是"read + click approve"模式的核心——人有最终控制权。

---

## 5. Interview Q&A

### Q1: "Walk me through your Ticket-to-Resolution Agent architecture."

**A (2 min version):**

The agent has an explicit six-step pipeline: receive → classify → retrieve → draft → human gate → execute.

Classification uses Claude's `tool_choice` parameter to force a single structured tool call — the model must return `{category, priority, confidence, rationale}` as a typed object, never free text. That eliminates the "parse whatever the LLM says" fragility.

Retrieval is RAG: the ticket text gets embedded with `sentence-transformers` and we do cosine similarity search against a KB of IT runbooks. I abstracted the vector store behind a `VectorStore` protocol so the default backend is pure numpy — no Docker, no database, runs in CI offline. There's also a `PgVectorStore` implementation backed by pgvector that's a drop-in swap via an env variable.

The draft node has a hard faithfulness constraint in the system prompt: the LLM may only use facts from the retrieved context. If the KB doesn't cover the issue, it must recommend reassigning or escalating — it's not allowed to invent steps or SLAs.

The critical design decision is the human gate. `run_to_gate()` classifies, retrieves, drafts, persists everything to SQLite, then returns. Nothing is executed. A separate `approve()` or `reject()` call resumes the pipeline. This means the LLM never triggers any action — it only produces a proposal. All execution goes through `mock_actions.py`, which is a hard red line in the code: it only logs and returns structured results, never touches a real ticketing or email system.

---

### Q2: "How does the SSE streaming work? What was the tricky part?"

**A:**

The streaming endpoint runs `messages.stream()` and yields individual tokens as SSE `data:` events — that part is straightforward. The tricky part is that the caller needs not just the visible reply text but also structured disposition metadata — which team to reassign to, which chunk IDs were cited — and that metadata arrives at the end of the stream, not the beginning.

My solution is a `<<<META>>>` delimiter. The model is instructed to write the customer-facing reply first, then output the literal marker, then a JSON object with the disposition fields. The `stream_draft()` function maintains two pointers: `full` (everything received so far) and `emitted` (how much has been forwarded to the caller). When each delta arrives, it only emits up to `marker_pos` if the marker has appeared, or up to `len(full) - len(marker)` as a safety tail if not — to prevent emitting half a marker. The marker is stripped before the caller ever sees it.

The test for this — `test_stream_emits_status_token_done` — asserts that `"<<<META>>>"` does not appear anywhere in the HTTP response body, which confirms the design holds.

---

### Q3: "How do you test something that relies on an LLM and an embedding model?"

**A:**

Everything is injectable. The `classify()`, `draft()`, and `retrieve()` functions accept an optional `client` or `embedder` argument. If none is passed, they instantiate the real thing. In tests, you pass fakes.

For the LLM, I monkeypatch `anthropic.Anthropic` and inject a `FakeClient` whose `messages.create()` pops responses from a pre-loaded list. The response shapes are `SimpleNamespace` objects that match the real API's structure — `stop_reason="tool_use"`, content blocks with `type="tool_use"`, `name`, `id`, and `input`. The tests verify that the node correctly *uses* the structured result, not that the LLM produces it correctly.

For embeddings, `FakeEmbedder` produces deterministic vectors from a hash bag-of-words. I found during development that 64 dimensions gave too many collisions across the 7 KB documents — the VPN query didn't reliably rank the VPN runbook in the top 4. Bumping to 512 dimensions fixed it. That trade-off — dim=64 is fast but unstable for this KB size — was a genuine discovery during debugging, not a theoretical choice.

The result: `pytest` passes in 0.6 seconds with zero API calls, zero model downloads, and no Docker.

---

### Q4: "What's the difference between tool-forced classification and just asking the model to output JSON?"

**A:**

When you ask the model to "respond in JSON", you're relying on the model to consistently produce valid JSON in the right shape. It usually does, but under edge cases — unusual ticket content, long context, model temperature — it might output explanation text before the JSON, or use a slightly different key name, or add trailing commentary. Then your parsing code breaks in production on an input you didn't anticipate.

`tool_choice={"type":"tool","name":"classify_ticket"}` delegates the structure enforcement to the API layer. The model *cannot* respond with free text when a specific tool is forced — it's a constraint the API enforces before the response is returned. You get `block.input["category"]` as a Python string, guaranteed. It's the same principle as a typed function signature vs. parsing a free-form string argument.

The trade-off is that tool-forced calls are slightly more expensive (the tool schema adds tokens) and less flexible for exploratory outputs. But for structured classification where correctness and parseability are non-negotiable, it's the right call.

---

### Q5: "Why does the agent never call the real ticketing system? Isn't that the whole point?"

**A:**

This is a portfolio project, so the obvious answer is "no production system to call." But the design choice has a real principle behind it: in agent systems, the riskiest moment is the first side effect. Once you've sent an email, closed a ticket, or modified a user's access, you can't easily undo it. The human gate is where you pay the one-time cost of a human review in exchange for knowing that every side effect was intentional.

`mock_actions.py` exists separately from the nodes and has an explicit comment: "This package will NEVER import or call any real ticketing/email/write-endpoint." If this agent were going into production, the path to real execution would be: replace the mock implementations in `mock_actions.py` while keeping the gate logic identical. The rest of the pipeline doesn't change at all.

That's a design choice that's easy to explain and easy to verify — you can read the red line in `__init__.py` in 30 seconds.

---

### Q6: "How do you measure whether the agent is actually doing the right thing?"

**A:**

Two metrics, measured separately:

**Classification accuracy**: 20 hand-labeled tickets with gold `category` and `priority`. Run `classify()` on each, compare to gold. We get 95% category accuracy and 100% priority within ±1 band. The one misclassification is a billing question that gets classified as `software_install` — defensible but wrong. Knowing your error cases is important; I can explain exactly where the model is confused.

**Faithfulness**: For a subset, run the full retrieve + draft pipeline, then pass the `(reply_text, retrieved_chunks)` pair to a separate LLM judge. The judge uses a tool-forced `score_faithfulness` tool — same pattern as the classifier — and gives a 0–1 score for "every factual claim in the reply is supported by the provided context." Mean across 6 samples: 92%. The judge is also injectable, so tests can stub it without making a real API call.

The key insight is that these are *system evals*, not unit tests. Unit tests verify the code is correct. Evals verify the LLM's outputs are useful. Both matter and neither replaces the other.

---

### Q7: "Tell me about a design decision you'd change."

**Honest answer:**

The `<<<META>>>` approach for SSE is clever but fragile. If the model fails to output the marker — under unusual conditions, unusual ticket content, long context — the fallback is to escalate, which is safe but means the human always gets routing wrong for those tickets. A more robust design would be a two-pass approach: stream the visible reply tokens from a free-text `messages.stream()` call, then make a second short non-streaming call with `tool_choice` to get the structured disposition. You'd pay one extra API call per streamed draft, but the structure would be guaranteed.

I chose the single-pass approach because it's simpler to explain and demo, and the fallback-to-escalate behaviour is safe. But in production, I'd move to the two-pass design.

---

## 6. 现场 Demo 脚本

### 准备（一次性）
```bash
cd ticket-resolution-agent
pip install -r requirements.txt
cp .env.example .env   # 填入 ANTHROPIC_API_KEY
python -m ticket_agent.kb.ingest  # 建向量索引，只需一次
```

### Demo 路径 A — CLI 交互（最直观）
```bash
python -m ticket_agent.cli --ticket data/tickets/inbox/vpn-cant-connect.json
# 看到: classify → retrieve → draft 输出
# 提示: [a]pprove / [e]dit / [r]eject → 按 a
# 看到: execute → audit log
```

### Demo 路径 B — HTTP / SSE（技术面试必用）
```bash
# 终端 1
uvicorn ticket_agent.app:app --reload

# 终端 2 — 建 KB 索引
curl -s -X POST localhost:8000/kb/ingest | python3 -m json.tool

# 终端 2 — 看 SSE 流
curl -N -X POST localhost:8000/tickets/stream \
  -H 'content-type: application/json' \
  -d '{"subject":"Can'\''t connect to VPN","body":"GlobalProtect failed after password change"}'
# 观察: event: status → event: token (逐 token) → event: done

# 终端 2 — 提交工单（非流式，拿 ticket_id）
curl -s -X POST localhost:8000/tickets \
  -H 'content-type: application/json' \
  -d '{"subject":"Laptop dead","body":"Won'\''t turn on, have presentation tomorrow"}' \
  | python3 -m json.tool

# 终端 2 — 人审通过（用上面拿到的 id，假设是 1）
curl -s -X POST localhost:8000/tickets/1/approve \
  -H 'content-type: application/json' -d '{}' | python3 -m json.tool

# 终端 2 — 查看完整审计日志
curl -s localhost:8000/tickets/1 | python3 -m json.tool

# 可选：带修改的 approve
curl -s -X POST localhost:8000/tickets/2/approve \
  -H 'content-type: application/json' \
  -d '{"edited_reply": "Fixed the issue — re-entered credentials and VPN connected."}' \
  | python3 -m json.tool
```

### Demo 路径 C — 离线测试（证明可测性）
```bash
pytest -v  # 全程不需要 API key，29 个用例，~0.6s
```

### Demo 路径 D — Eval（量化结果）
```bash
python -m ticket_agent.kb.ingest
python -m ticket_agent.eval
# 输出: Classification accuracy + faithfulness scorecard
```

---

## 7. 数字结论快查

| 指标 | 数值 | 来源 |
|------|------|------|
| 分类准确率（category） | 95% | eval/labeled_tickets.jsonl 20 条 |
| 优先级精确匹配 | 80% | 同上 |
| 优先级 ±1 准确率 | 100% | 同上 |
| Faithfulness（LLM-as-judge） | 92% | 6 条子集，tool-forced judge |
| 离线测试 | 29/29 通过 | pytest，0.6s，无 API key |
| Python 代码量 | ~1,200 行 | 不含测试数据和 yaml |
| KB runbooks | 7 篇 | data/kb/*.md |
| 标注测试工单 | 20 条 | eval/labeled_tickets.jsonl |
| 人审 gate 前执行动作数 | 0 | 代码层红线 |

---

*最后一条是重点：在 approve 调用之前，mock_actions 里的任何函数都不会被调用——这不是注释，是可以在测试里验证的代码路径。*
