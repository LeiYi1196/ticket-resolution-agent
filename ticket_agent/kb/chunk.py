"""Markdown → 重叠分块.

简单按词数近似 token 切分（避免引入 tokenizer 依赖）。按 markdown 段落聚合，
段落累计到 chunk_tokens 上限就切一刀，并回退 chunk_overlap 个词作为下一块开头，
保证跨块的上下文不被硬切断。
"""

from __future__ import annotations

from dataclasses import dataclass

from ticket_agent.config import load_settings


@dataclass(frozen=True)
class Chunk:
    """一段待 embedding 的 KB 文本。"""
    doc_id: str
    chunk_id: str       # "<doc_id>#<序号>"
    text: str


def _split_words(text: str) -> list[str]:
    return text.split()


def chunk_markdown(doc_id: str, text: str,
                   chunk_tokens: int | None = None,
                   chunk_overlap: int | None = None) -> list[Chunk]:
    """把单篇 markdown 切成重叠块。"""
    cfg = load_settings()["retrieval"]
    chunk_tokens = chunk_tokens or cfg["chunk_tokens"]
    chunk_overlap = chunk_overlap or cfg["chunk_overlap"]

    # 按段落（空行分隔）聚合，保持语义边界
    paragraphs = [p.strip() for p in text.split("\n\n") if p.strip()]

    chunks: list[Chunk] = []
    buffer: list[str] = []          # 当前块的词
    idx = 0

    def flush() -> None:
        nonlocal buffer, idx
        if not buffer:
            return
        chunks.append(Chunk(doc_id=doc_id, chunk_id=f"{doc_id}#{idx}", text=" ".join(buffer)))
        idx += 1
        # 回退 overlap 个词作为下一块的开头
        buffer = buffer[-chunk_overlap:] if chunk_overlap > 0 else []

    for para in paragraphs:
        words = _split_words(para)
        # 单段就超长：先把已有 buffer 落块，再把超长段拆进多块
        for word in words:
            buffer.append(word)
            if len(buffer) >= chunk_tokens:
                flush()
    # 收尾：剩余 buffer 落块（避免和上一块完全重复）
    if buffer and (not chunks or " ".join(buffer) != chunks[-1].text):
        chunks.append(Chunk(doc_id=doc_id, chunk_id=f"{doc_id}#{idx}", text=" ".join(buffer)))

    return chunks
