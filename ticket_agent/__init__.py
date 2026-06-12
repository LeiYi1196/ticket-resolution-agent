"""ticket_agent —— IT 工单处理 agent（接收 → 分类 → RAG 检索 → 草稿 → 人审 → 执行）.

定位:
    把一张 IT 工单从「收到」推进到「可执行的处置建议」：LLM 分类+定优先级 →
    RAG 检索内部知识库 → 生成回复草稿 + 处置建议 → 人工审批 gate → 执行并留全程日志。

红线（不可妥协）:
    - **本包绝不接触真实系统**：不得 import / 调用任何真实工单系统 / 邮件 / 下单 / 外部
      写操作端点。所有「执行」(关单 / 转派) 都走 `mock_actions`，仅打日志、不产生外部副作用。
    - 任何「执行」动作必须在**人工审批 gate 之后**才发生；pipeline 跑到 awaiting_approval
      就停下落盘，approve/reject 是独立的一次调用。
"""

from __future__ import annotations
