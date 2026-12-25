"""Attach content.table/content.image items to their parent text item."""
from __future__ import annotations

MEDIA = {"content.table", "content.image"}


def _walk(node):
    if isinstance(node, list):
        for item in node:
            yield from _walk(item)
        return
    if not isinstance(node, dict):
        return
    yield node
    yield from _walk(node.get("children") or [])


def link_tree(tree):
    changed = 0
    for node in _walk(tree.get("outline")):
        items = node.get("items") or []
        texts = [it for it in items if it.get("paradigm_id") not in MEDIA]
        media = [it for it in items if it.get("paradigm_id") in MEDIA]
        if not media:
            continue
        media_by_parent = {}
        for it in media:
            pid = it.get("parent_item_id")
            if pid and any(str(t.get("id")) == str(pid) for t in texts):
                media_by_parent[pid] = media_by_parent.get(pid, 0) + 1
                continue
            page = it.get("page") or 0
            parent = None
            if texts:
                # prefer same-page text item, then nearest page, then first text item
                same = [t for t in texts if (t.get("page") or 0) == page]
                parent = same[0] if same else min(texts, key=lambda t: abs((t.get("page") or 0) - page))
            if parent is not None:
                it["parent_item_id"] = parent.get("id")
                it["parent_node_id"] = node.get("id")
                it["parent_type"] = "item"
                it["parent_title"] = parent.get("title") or ""
                media_by_parent.setdefault(parent.get("id"), 0)
                changed += 1
            else:
                it["parent_item_id"] = None
                it["parent_node_id"] = node.get("id")
                it["parent_type"] = "node"
                changed += 1
        # annotate parent text items for quick UI display
        for t in texts:
            n = media_by_parent.get(t.get("id"), 0)
            if n:
                t["media_child_count"] = n
    return changed
