"""统一的版本记录（类似 git 的提交历史）。

解决：片段、规则、资料各自更新，需要一条可回溯的修订链：谁在什么时候改了什么，能看差异、能回滚。
边界：只记录与回滚数据库快照，不存二进制、不做分支合并。
"""

from __future__ import annotations

import difflib
import json

from sqlalchemy import func, select

from db.models import DocChunk, FileMeta, OutlineNode, Revision, RuleLib

ENTITY_LABEL = {"chunk": "片段", "rule": "规则", "file": "资料", "node": "大纲节点"}
ACTION_LABEL = {"create": "新建", "update": "修改", "delete": "删除", "restore": "回滚"}

SNAPSHOT_FIELDS = {
    "chunk": ("chunk_text", "page", "page_end", "tokens", "summary", "clause", "chunk_idx"),
    "rule": ("rule_code", "rule_text", "source_spec", "clause_no", "condition_json", "risk_level"),
    "file": ("file_name", "library", "summary", "doc_type"),
    "node": ("number", "title", "summary", "level", "parent_id", "sort"),
}


def snapshot_of(row) -> dict:
    kind = {DocChunk: "chunk", RuleLib: "rule", FileMeta: "file", OutlineNode: "node"}.get(type(row))
    if kind is None:
        return {}
    return {name: getattr(row, name, None) for name in SNAPSHOT_FIELDS[kind]}


def _next_rev(sess, entity_type: str, entity_id: int) -> int:
    last = sess.scalar(
        select(func.max(Revision.rev)).where(
            Revision.entity_type == entity_type, Revision.entity_id == entity_id
        )
    )
    return int(last or 0) + 1


def record(
    sess,
    entity_type: str,
    entity_id: int,
    snapshot: dict,
    action: str = "update",
    message: str = "",
    author: str = "local",
) -> Revision:
    if action == "create":
        # 实体被删后 SQLite 可能复用 id，新建时清掉上一世的历史
        sess.query(Revision).filter(
            Revision.entity_type == entity_type, Revision.entity_id == entity_id
        ).delete()
        sess.commit()
    rev = _next_rev(sess, entity_type, entity_id)
    row = Revision(
        entity_type=entity_type,
        entity_id=entity_id,
        rev=rev,
        action=action,
        snapshot=json.dumps(snapshot, ensure_ascii=False),
        message=(message or "")[:300],
        author=author,
        parent_rev=rev - 1 if rev > 1 else None,
    )
    sess.add(row)
    sess.commit()
    return row


def _iso(value) -> str | None:
    if value is None:
        return None
    text = value.isoformat()
    if "+" not in text and not text.endswith("Z"):
        text += "+00:00"
    return text


def serialize(row: Revision) -> dict:
    return {
        "id": row.id,
        "entity_type": row.entity_type,
        "entity_id": row.entity_id,
        "rev": row.rev,
        "action": row.action,
        "action_label": ACTION_LABEL.get(row.action, row.action),
        "message": row.message or "",
        "author": row.author or "local",
        "created_at": _iso(row.created_at),
    }


def history(sess, entity_type: str, entity_id: int, limit: int = 100) -> list[dict]:
    rows = sess.scalars(
        select(Revision)
        .where(Revision.entity_type == entity_type, Revision.entity_id == entity_id)
        .order_by(Revision.rev.desc())
        .limit(limit)
    ).all()
    return [serialize(row) for row in rows]


def get(sess, rev_id: int) -> Revision | None:
    return sess.get(Revision, rev_id)


def diff(sess, from_id: int, to_id: int) -> dict:
    left, right = sess.get(Revision, from_id), sess.get(Revision, to_id)
    if left is None or right is None:
        raise KeyError("找不到版本")
    a = json.dumps(json.loads(left.snapshot), ensure_ascii=False, indent=2, sort_keys=True)
    b = json.dumps(json.loads(right.snapshot), ensure_ascii=False, indent=2, sort_keys=True)
    lines = list(
        difflib.unified_diff(
            a.splitlines(),
            b.splitlines(),
            fromfile=f"v{left.rev}",
            tofile=f"v{right.rev}",
            lineterm="",
        )
    )
    return {"from": serialize(left), "to": serialize(right), "diff": "\n".join(lines)}


def restore(sess, rev_id: int) -> Revision:
    """把某个版本写回业务表，并记一条 restore 版本。"""
    row = sess.get(Revision, rev_id)
    if row is None:
        raise KeyError("找不到版本")
    data = json.loads(row.snapshot)

    if row.entity_type == "chunk":
        target = sess.get(DocChunk, row.entity_id)
        if target is None:
            raise KeyError("片段已不存在")
        for name in SNAPSHOT_FIELDS["chunk"]:
            if name in data:
                setattr(target, name, data[name])
        target.version = (target.version or 1) + 1
    elif row.entity_type == "rule":
        target = sess.get(RuleLib, row.entity_id)
        if target is None:
            raise KeyError("规则已不存在")
        for name in SNAPSHOT_FIELDS["rule"]:
            if name in data:
                setattr(target, name, data[name])
    elif row.entity_type == "node":
        target = sess.get(OutlineNode, row.entity_id)
        if target is None:
            raise KeyError("大纲节点已不存在")
        for name in SNAPSHOT_FIELDS["node"]:
            if name in data:
                setattr(target, name, data[name])
    elif row.entity_type == "file":
        target = sess.get(FileMeta, row.entity_id)
        if target is None:
            raise KeyError("资料已不存在")
        for name in ("summary", "library", "doc_type"):
            if name in data:
                setattr(target, name, data[name])
    else:
        raise KeyError("不支持的实体类型")

    sess.add(target)
    sess.commit()
    return record(
        sess,
        row.entity_type,
        row.entity_id,
        data,
        action="restore",
        message=f"回滚到 v{row.rev}",
    )
