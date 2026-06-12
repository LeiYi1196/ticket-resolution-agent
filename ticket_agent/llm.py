"""Anthropic 客户端构造（统一入口）.

约定：无 ANTHROPIC_API_KEY 时抛 RuntimeError，由上层 FastAPI 翻成 503（配置问题，
不是 bug）。测试通过 patch("anthropic.Anthropic") 全程拦截，不需要真 key。
"""

from __future__ import annotations

import os

from ticket_agent._env import _ensure_dotenv


def get_client():
    """构造 anthropic.Anthropic；缺 key 抛 RuntimeError。"""
    _ensure_dotenv()
    api_key = os.getenv("ANTHROPIC_API_KEY")
    if not api_key:
        raise RuntimeError("ANTHROPIC_API_KEY is not set. Add it to your .env file.")
    import anthropic
    return anthropic.Anthropic(api_key=api_key)
