"""不依赖外部模型的树形 RAG。

目录按 项目 → 资料类型 → 文件 → 语义片段 组织：文件下面是按 token 预算切出的片段，
每段带摘要、页码区间和 token 数，方便快速扫读与定位。检索先做轻量词法评分，再返回层级路径。
它不是最终语义检索，而是无模型可运行的确定性基线，后续可与 sqlite-vec 结果融合。
"""

from __future__ import annotations

import re
from collections import defaultdict

from sqlalchemy import select

from db.models import DocChunk, FileMeta

# 资料类型的中文显示名；未知类型归为「其他资料」
TYPE_LABELS = {"rule": "规则材料", "case": "案例材料"}
DEFAULT_PROJECT = "默认项目"


def _tokens(text: str) -> set[str]:
    return {x.lower() for x in re.findall(r"[\u4e00-\u9fff]|[a-zA-Z0-9+.-]+", text or "")}


def _type_label(doc_type: str | None) -> str:
    return TYPE_LABELS.get(doc_type or "", "其他资料")


def _preview(text: str | None, limit: int = 90) -> str:
    flat = " ".join((text or "").split())
    return flat[:limit] + ("…" if len(flat) > limit else "")


def _project_label(project_id: str | None) -> str:
    return project_id or DEFAULT_PROJECT


def _page_text(start: int | None, end: int | None) -> str:
    if start is None:
        return "未标注页码"
    if end is None or end == start:
        return f"第 {start} 页"
    return f"第 {start}–{end} 页"


def build_tree(
    session,
    library: str | None = None,
    project_id: str | None = None,
    published_only: bool = False,
) -> dict:
    """返回 文件 → 语义段落 的扁平结构（可按库过滤）。"""
    file_stmt = select(FileMeta)
    chunk_stmt = select(DocChunk)
    if library:
        file_stmt = file_stmt.where(FileMeta.library == library)
    if project_id:
        file_stmt = file_stmt.where(FileMeta.project_id == project_id)
    if published_only:
        file_stmt = file_stmt.where(FileMeta.status == "published")

    files = list(session.scalars(file_stmt.order_by(FileMeta.id.desc())))
    file_ids = {f.id for f in files}
    chunks_by_file: dict[int, list[DocChunk]] = defaultdict(list)
    for chunk in session.scalars(
        chunk_stmt.order_by(DocChunk.file_meta_id, DocChunk.chunk_idx, DocChunk.id)
    ):
        if chunk.file_meta_id in file_ids:
            chunks_by_file[chunk.file_meta_id].append(chunk)

    nodes = []
    for fmeta in files:
        chunks = chunks_by_file.get(fmeta.id, [])
        pages = sorted({c.page for c in chunks if c.page})
        nodes.append(
            {
                "id": f"file:{fmeta.id}",
                "label": fmeta.file_name,
                "kind": "file",
                "file_id": fmeta.id,
                "library": fmeta.library or "doc",
                "doc_type": fmeta.doc_type,
                "pages": len(pages),
                "chunks": len(chunks),
                "tokens": sum(c.tokens or 0 for c in chunks),
                "summary": fmeta.summary
                or (_preview(chunks[0].chunk_text) if chunks else "尚未解析出内容"),
                "children": [
                    {
                        "id": f"chunk:{c.id}",
                        "label": c.summary or _preview(c.chunk_text),
                        "kind": "chunk",
                        "chunk_id": c.id,
                        "index": (c.chunk_idx or 0) + 1,
                        "page": c.page,
                        "page_end": c.page_end,
                        "tokens": c.tokens,
                        "summary": c.summary or _preview(c.chunk_text),
                    }
                    for c in chunks
                ],
            }
        )

    total_chunks = sum(n["chunks"] for n in nodes)
    root = {
        "id": "root",
        "label": "规则库" if library == "rule" else ("资料库" if library == "doc" else "知识库"),
        "kind": "root",
        "summary": f"{len(nodes)} 份文件 · {total_chunks} 段" if nodes else "还没有资料",
        "children": nodes,
    }
    return root


def count_leaves(node: dict) -> int:
    """统计子树下的片段数，用于目录摘要。"""
    children = node.get("children") or []
    if not children:
        return 1 if node.get("chunk_id") else 0
    return sum(count_leaves(child) for child in children)


def lexical_search(
    session,
    query: str,
    top_k: int = 8,
    project_id: str | None = None,
    library: str | None = None,
) -> list[dict]:
    terms = _tokens(query)
    stmt = select(DocChunk, FileMeta).join(FileMeta, FileMeta.id == DocChunk.file_meta_id)
    if project_id:
        stmt = stmt.where(DocChunk.project_id == project_id)
    if library:
        stmt = stmt.where(FileMeta.library == library)
    results = []
    for chunk, file_meta in session.execute(stmt):
        score = len(terms & _tokens(chunk.chunk_text))
        if score <= 0:
            continue
        results.append(
            {
                "chunk_id": chunk.id,
                "text": chunk.chunk_text,
                "page": chunk.page,
                "page_end": chunk.page_end,
                "tokens": chunk.tokens,
                "summary": chunk.summary,
                "clause": chunk.clause,
                "spec": file_meta.file_name,
                "project": _project_label(file_meta.project_id),
                "doc_type": _type_label(file_meta.doc_type),
                "score": score,
                "path": [
                    _project_label(file_meta.project_id),
                    _type_label(file_meta.doc_type),
                    file_meta.file_name,
                    _page_text(chunk.page, chunk.page_end),
                ],
            }
        )
    return sorted(results, key=lambda x: (-x["score"], x["chunk_id"]))[:top_k]
