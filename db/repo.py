"""业务表读写封装。

解决：把会话、消息、规则、追踪等读写集中到一处，服务层不直写 SQL。
边界：只做读写封装，不含业务规则与判定逻辑。
"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session as OrmSession

from db.models import ChatHistory, RuleLib, Session, TraceLog


def _iso(value: datetime | None) -> str | None:
    """SQLite 存的是无时区 UTC，输出时补上 +00:00，前端才不会当成本地时间。"""
    if value is None:
        return None
    return (value if value.tzinfo else value.replace(tzinfo=UTC)).isoformat()


def utcnow() -> datetime:
    return datetime.now(UTC)


# ===== 会话 =====
def create_session(sess: OrmSession, session_id: str, user_id: str | None = None) -> Session:
    s = Session(
        session_id=session_id, user_id=user_id, created_at=utcnow(), last_active_at=utcnow()
    )
    sess.add(s)
    sess.commit()
    return s


def touch_session(sess: OrmSession, session_id: str) -> None:
    s = sess.get(Session, session_id)
    if s is not None:
        s.last_active_at = utcnow()
        sess.commit()


def list_sessions(sess: OrmSession, limit: int = 50) -> list[dict]:
    """按最近活跃排序，带每条会话的消息数与首条用户提问。"""
    sessions = list(
        sess.scalars(select(Session).order_by(Session.last_active_at.desc()).limit(limit))
    )
    out = []
    for s in sessions:
        rows = list(
            sess.scalars(
                select(ChatHistory)
                .where(ChatHistory.session_id == s.session_id)
                .order_by(ChatHistory.id.asc())
            )
        )
        first_user = next((r.content for r in rows if r.role == "user"), "")
        out.append(
            {
                "session_id": s.session_id,
                "title": s.title or (first_user[:40] if first_user else "新对话"),
                "created_at": _iso(s.created_at),
                "last_active_at": _iso(s.last_active_at),
                "messages": len(rows),
            }
        )
    return out


def get_messages(sess: OrmSession, session_id: str) -> list[dict]:
    rows = list(
        sess.scalars(
            select(ChatHistory)
            .where(ChatHistory.session_id == session_id)
            .order_by(ChatHistory.id.asc())
        )
    )
    return [
        {
            "role": r.role,
            "content": r.content,
            "created_at": _iso(r.created_at),
        }
        for r in rows
    ]


def set_title_if_empty(sess: OrmSession, session_id: str, title: str) -> None:
    s = sess.get(Session, session_id)
    if s is not None and not s.title:
        s.title = title[:120]
        sess.commit()


def rename_session(sess: OrmSession, session_id: str, title: str) -> None:
    s = sess.get(Session, session_id)
    if s is not None:
        s.title = (title or "")[:120] or None
        sess.commit()


def delete_session(sess: OrmSession, session_id: str) -> None:
    sess.query(ChatHistory).filter(ChatHistory.session_id == session_id).delete()
    s = sess.get(Session, session_id)
    if s is not None:
        sess.delete(s)
    sess.commit()


# ===== 消息 =====
def add_chat(
    sess: OrmSession,
    session_id: str,
    role: str,
    content: str,
    state_snapshot: str | None = None,
    trace_id: str | None = None,
) -> ChatHistory:
    m = ChatHistory(
        session_id=session_id,
        role=role,
        content=content,
        state_snapshot=state_snapshot,
        trace_id=trace_id,
    )
    sess.add(m)
    sess.commit()
    return m


# ===== 规则 =====
def add_rule(
    sess: OrmSession,
    rule_code: str,
    rule_text: str,
    source_spec: str | None = None,
    clause_no: str | None = None,
    condition_json: str | None = None,
    risk_level: str | None = None,
    status: str = "active",
    file_meta_id: int | None = None,
) -> RuleLib:
    r = RuleLib(
        rule_code=rule_code,
        rule_text=rule_text,
        source_spec=source_spec,
        clause_no=clause_no,
        condition_json=condition_json,
        risk_level=risk_level,
        status=status,
        file_meta_id=file_meta_id,
    )
    sess.add(r)
    sess.flush()  # 先拿到 id，自动标注要写 rule_lib 归一列与 rule_tag
    try:
        from db.views import classify_rule

        classify_rule(sess, r)
    except Exception:  # 标注失败不影响规则入库
        pass
    sess.commit()
    return r


def list_rules(sess: OrmSession, status: str = "active") -> list[RuleLib]:
    return list(sess.scalars(select(RuleLib).where(RuleLib.status == status)).all())


# ===== 追踪 =====
def add_trace(
    sess: OrmSession,
    trace_id: str,
    action: str,
    target: str | None = None,
    args_digest: str | None = None,
    status: str = "ok",
    cost_ms: int | None = None,
) -> TraceLog:
    t = TraceLog(
        trace_id=trace_id,
        action=action,
        target=target,
        args_digest=args_digest,
        status=status,
        cost_ms=cost_ms,
    )
    sess.add(t)
    sess.commit()
    return t
