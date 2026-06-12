"""配置加载：读取 config/settings.yaml，进程内缓存一次。

环境变量优先级高于 yaml（方便容器/CI 覆盖模型与向量后端）。
"""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

# repo 根目录（本文件在 ticket_agent/ 下，上一层即根）
ROOT = Path(__file__).resolve().parent.parent
SETTINGS_PATH = Path(os.environ.get("SETTINGS_PATH", str(ROOT / "config" / "settings.yaml")))


@lru_cache(maxsize=1)
def load_settings() -> dict[str, Any]:
    """读取并缓存 settings.yaml。"""
    with SETTINGS_PATH.open(encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def classify_model() -> str:
    return os.environ.get("CLASSIFY_MODEL") or load_settings()["llm"]["model"]


def draft_model() -> str:
    return os.environ.get("DRAFT_MODEL") or load_settings()["llm"]["model"]


def judge_model() -> str:
    return os.environ.get("JUDGE_MODEL") or load_settings()["llm"]["model"]


def vector_backend() -> str:
    """memory（默认）| pgvector，环境变量优先。"""
    return os.environ.get("VECTOR_BACKEND") or load_settings()["vector_store"]["backend"]
