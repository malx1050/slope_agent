"""多轮上下文：把会话历史整理成发给模型的消息序列。

职责只有一件：在预算内提供「最近几轮 + 更早轮次的摘要」，并保留指代线索。
边界：不调用模型、不改库；压缩用摘录式规则，保证确定性。
"""

from __future__ import annotations

import json

MAX_TURNS = 10
MAX_CHARS = 6000


def _assistant_text(content: str) -> str:
    """助手消息存的是 JSON payload，取结论与补充说明。"""
    try:
        payload = json.loads(content)
    except (TypeError, ValueError):
        return (content or "").strip()
    answer = payload.get("answer") or {}
    parts = [answer.get("conclusion") or "", answer.get("notes") or ""]
    return "\n".join(part.strip() for part in parts if part and part.strip())


def _rows(session_factory, session_id: str) -> list[dict]:
    from db import repo

    sess = session_factory()
    try:
        messages = repo.get_messages(sess, session_id)
    finally:
        sess.close()
    return messages or []


def build_history(session_factory, session_id: str, turns: int = MAX_TURNS, budget: int = MAX_CHARS) -> list[dict]:
    """返回 [{role, content}]，从旧到新；超预算时丢弃最旧的轮次。"""
    rows = _rows(session_factory, session_id)
    history: list[dict] = []
    for row in rows:
        role = row.get("role") or ""
        content = row.get("content") or ""
        if role == "user":
            text = content.strip()
            if text:
                history.append({"role": "user", "content": text})
        elif role == "assistant":
            text = _assistant_text(content)
            if text:
                history.append({"role": "assistant", "content": text[:1200]})
    # 只保留最近 turns 轮（一问一答算一轮）
    if len(history) > turns * 2:
        history = history[-turns * 2 :]
    # 预算裁剪：从最新往回装，装不下就丢最早的
    kept: list[dict] = []
    used = 0
    for item in reversed(history):
        cost = len(item["content"]) + 20
        if used + cost > budget:
            break
        kept.append(item)
        used += cost
    kept.reverse()
    # 丢掉开头孤立的 assistant（避免无上下文的半截对话）
    while kept and kept[0]["role"] != "user":
        kept.pop(0)
    return kept


def session_state(session_factory, session_id: str) -> dict:
    """从最近一轮回答里抽出可复用的实体，供指代消解参考。"""
    rows = _rows(session_factory, session_id)
    state = {"last_evidence": [], "last_question": "", "last_conclusion": ""}
    for row in reversed(rows):
        if not state["last_question"] and row.get("role") == "user":
            state["last_question"] = (row.get("content") or "")[:200]
        if not state["last_conclusion"] and row.get("role") == "assistant":
            text = _assistant_text(row.get("content") or "")
            if text:
                state["last_conclusion"] = text[:300]
        if state["last_question"] and state["last_conclusion"]:
            break
    return state
