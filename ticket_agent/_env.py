"""轻量 .env 加载器（零依赖）.

进程内只加载一次，按候选路径找到第一个 .env 即注入 os.environ。
不覆盖外部已设置的环境变量，方便 CI/容器里用真实环境变量覆盖本地 .env。
"""

from __future__ import annotations

import os
from pathlib import Path

# 加载状态标记：保证一个进程内只读一次 .env
_dotenv_loaded = False

# 候选路径：当前工作目录、本包上层（repo 根）
_ENV_CANDIDATES = [
    Path.cwd() / ".env",
    Path(__file__).resolve().parent.parent / ".env",
]


def _load_env_file(path: Path) -> None:
    """把 KEY=VALUE 形式的 .env 注入环境变量（已存在的不覆盖）。"""
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        # 跳过空行与注释
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key, value = key.strip(), value.strip().strip('"').strip("'")
        # 不覆盖外部已设置的环境变量
        os.environ.setdefault(key, value)


def _ensure_dotenv() -> None:
    """加载第一个找到的 .env（幂等）。"""
    global _dotenv_loaded
    if _dotenv_loaded:
        return
    for candidate in _ENV_CANDIDATES:
        if candidate.exists():
            _load_env_file(candidate)
            break
    _dotenv_loaded = True
