"""语义切分：用句子向量判断语义边界，替代固定 token 窗口。

思路：把每页文本拆成句子，调用本地编码服务得到句向量，相邻句子相似度明显下降处切段；
标题行前强制断开；再用长度约束兜底（太短合并、太长在次低点再切）。
编码服务不可用时退回按段落/句子长度切分，保证离线可用。
"""

from __future__ import annotations

import math
import re

from utils.clean import is_heading
from utils.text import count_tokens, normalize

_SENT = re.compile(r"(?<=[。；;！？!?\n])")


def sentences(pages: list[tuple[int, str]]) -> list[tuple[int, str]]:
    out: list[tuple[int, str]] = []
    for pno, text in pages:
        for part in _SENT.split(normalize(text)):
            part = part.strip()
            if len(part) >= 2:
                out.append((pno, part))
    return out


def _cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=False))
    na = math.sqrt(sum(x * x for x in a)) or 1.0
    nb = math.sqrt(sum(y * y for y in b)) or 1.0
    return dot / (na * nb)


def embed_sentences(texts: list[str], base_url: str, model: str, batch: int = 32) -> list[list[float]] | None:
    """批量取句向量；服务不可用返回 None。"""
    import httpx

    if not texts:
        return []
    url = f"{base_url.rstrip('/')}/embeddings"
    host = httpx.URL(base_url).host or ""
    trust_env = host not in {"127.0.0.1", "localhost", "::1", "0.0.0.0"}
    out: list[list[float]] = []
    try:
        with httpx.Client(timeout=60, trust_env=trust_env) as client:
            for i in range(0, len(texts), batch):
                resp = client.post(url, json={"model": model, "input": texts[i : i + batch]})
                resp.raise_for_status()
                out.extend(item["embedding"] for item in resp.json()["data"])
        return out
    except Exception:  # noqa: BLE001
        return None


def _pack_units(units: list[tuple[int, str]], vectors: list[list[float]] | None, min_chars: int, max_chars: int) -> list[dict]:
    """按边界分数与长度约束组合成段。"""
    if not units:
        return []

    # 相邻相似度
    sims: list[float] = []
    if vectors and len(vectors) == len(units):
        for i in range(len(units) - 1):
            sims.append(_cosine(vectors[i], vectors[i + 1]))
    else:
        sims = [1.0] * max(0, len(units) - 1)

    mean = sum(sims) / len(sims) if sims else 1.0
    var = sum((s - mean) ** 2 for s in sims) / len(sims) if sims else 0.0
    cut = mean - max(0.05, math.sqrt(var) * 0.6)

    chunks: list[dict] = []
    buf: list[tuple[int, str]] = []
    size = 0

    def flush() -> None:
        nonlocal buf, size
        if not buf:
            return
        text = "".join(s for _, s in buf).strip()
        pages = [p for p, _ in buf]
        if text:
            chunks.append(
                {
                    "text": text,
                    "tokens": count_tokens(text),
                    "page_start": min(pages),
                    "page_end": max(pages),
                }
            )
        buf, size = [], 0

    for i, (pno, sent) in enumerate(units):
        heading = is_heading(sent)
        boundary = False
        if i > 0:
            boundary = bool(sims[i - 1] < cut) or heading
        if boundary and size >= min_chars:
            flush()
        buf.append((pno, sent))
        size += len(sent)
        if size >= max_chars:
            flush()

    flush()

    # 太短的段并入前一段
    merged: list[dict] = []
    for chunk in chunks:
        if merged and len(chunk["text"]) < min_chars // 2 and len(merged[-1]["text"]) < max_chars:
            merged[-1]["text"] += chunk["text"]
            merged[-1]["tokens"] = count_tokens(merged[-1]["text"])
            merged[-1]["page_end"] = chunk["page_end"]
        else:
            merged.append(chunk)
    return merged


def segment(
    pages: list[tuple[int, str]],
    embed_base_url: str | None = None,
    embed_model: str = "bge-m3",
    min_chars: int = 200,
    max_chars: int = 800,
) -> list[dict]:
    """语义切分入口；无编码服务时退化为句子长度切分。"""
    units = sentences(pages)
    if not units:
        return []
    vectors = None
    # 句子太多时编码成本过高（本地 CPU 尤甚），退化为长度切分
    if embed_base_url and len(units) <= 600:
        vectors = embed_sentences([s for _, s in units], embed_base_url, embed_model)
    return _pack_units(units, vectors, min_chars, max_chars)
