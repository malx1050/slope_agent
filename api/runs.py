"""后台问答运行：把生成从 HTTP 连接里解耦。

解决：切页/断网时浏览器连接会断，生成不应中断；前端凭 run_id 续播。
边界：只负责运行状态与事件持久化，ReAct 逻辑仍在 core/agent.py。
"""

from __future__ import annotations

import json
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

from flask import Blueprint, Response, current_app, jsonify, request

from db.models import ChatEvent, ChatRun

bp = Blueprint("runs", __name__)


class RunManager:
    def __init__(self, session_factory, workers: int = 2):
        self.session_factory = session_factory
        self.executor = ThreadPoolExecutor(max_workers=max(1, workers), thread_name_prefix="chat-run")

    # ---------- 持久化 ----------
    def create(self, session_id: str, question: str) -> str:
        run_id = f"r_{uuid.uuid4().hex[:12]}"
        sess = self.session_factory()
        try:
            sess.add(ChatRun(id=run_id, session_id=session_id, question=question, status="running"))
            sess.commit()
        finally:
            sess.close()
        return run_id

    def append(self, run_id: str, seq: int, kind: str, payload: dict) -> None:
        sess = self.session_factory()
        try:
            sess.add(
                ChatEvent(
                    run_id=run_id,
                    seq=seq,
                    type=kind,
                    payload=json.dumps(payload, ensure_ascii=False),
                )
            )
            sess.commit()
        finally:
            sess.close()

    def finish(self, run_id: str, status: str, error: str | None = None) -> None:
        from datetime import UTC, datetime

        sess = self.session_factory()
        try:
            run = sess.get(ChatRun, run_id)
            if run is not None:
                run.status = status
                run.error = error
                run.finished_at = datetime.now(UTC)
                sess.commit()
        finally:
            sess.close()

    def get(self, run_id: str) -> dict | None:
        sess = self.session_factory()
        try:
            run = sess.get(ChatRun, run_id)
            if run is None:
                return None
            return {
                "run_id": run.id,
                "session_id": run.session_id,
                "status": run.status,
                "error": run.error,
                "question": run.question,
            }
        finally:
            sess.close()

    def events(self, run_id: str, after: int = 0) -> list[dict]:
        from sqlalchemy import select

        sess = self.session_factory()
        try:
            rows = sess.scalars(
                select(ChatEvent).where(ChatEvent.run_id == run_id, ChatEvent.seq > after).order_by(ChatEvent.seq)
            ).all()
            return [
                {"seq": row.seq, "type": row.type, "data": json.loads(row.payload or "{}")} for row in rows
            ]
        finally:
            sess.close()

    # ---------- 执行 ----------
    def start(self, app, session_id: str, question: str) -> str:
        run_id = self.create(session_id, question)
        self.executor.submit(self._execute, app, run_id, session_id, question)
        return run_id

    def _execute(self, app, run_id: str, session_id: str, question: str) -> None:
        seq = 0
        try:
            with app.app_context():
                agent = app.agent
                for event in agent.run_stream(session_id, question):
                    self.append(run_id, seq, event["event"], event["data"])
                    seq += 1
            self.finish(run_id, "done")
        except Exception as exc:  # noqa: BLE001 - 失败也要落一条事件，前端才能结束
            try:
                self.append(run_id, seq, "error", {"detail": str(exc)[:300]})
            except Exception:  # noqa: BLE001
                pass
            self.finish(run_id, "failed", str(exc)[:300])


@bp.post("/runs")
def create_run():
    body = request.get_json(silent=True) or {}
    session_id = (body.get("session_id") or "").strip()
    question = (body.get("question") or "").strip()
    if not session_id or not question:
        return jsonify({"detail": "session_id 和 question 不能为空"}), 400
    app = current_app._get_current_object()
    run_id = app.run_manager.start(app, session_id, question)
    return jsonify({"run_id": run_id, "session_id": session_id})


@bp.get("/sessions/<session_id>/runs/latest")
def latest_run(session_id: str):
    from sqlalchemy import select

    from db.models import ChatRun

    sess = current_app.session_factory()
    try:
        run = sess.scalars(
            select(ChatRun).where(ChatRun.session_id == session_id).order_by(ChatRun.created_at.desc()).limit(1)
        ).first()
        if run is None:
            return jsonify({"run": None})
        return jsonify(
            {
                "run": {
                    "run_id": run.id,
                    "status": run.status,
                    "question": run.question,
                    "created_at": run.created_at.isoformat() if run.created_at else None,
                }
            }
        )
    finally:
        sess.close()


@bp.get("/runs/<run_id>")
def get_run(run_id: str):
    data = current_app.run_manager.get(run_id)
    if data is None:
        return jsonify({"detail": "运行不存在"}), 404
    return jsonify(data)


@bp.get("/runs/<run_id>/events")
def run_events(run_id: str):
    """SSE：先补发 after 之后的旧事件，再持续推送新事件，直到运行结束。"""
    from_seq = request.args.get("after", type=int) or 0
    manager = current_app.run_manager
    if manager.get(run_id) is None:
        return jsonify({"detail": "运行不存在"}), 404

    def stream():
        cursor = from_seq
        idle = 0.0
        while True:
            rows = manager.events(run_id, cursor)
            for row in rows:
                cursor = row["seq"]
                payload = json.dumps(row["data"], ensure_ascii=False)
                yield f"id: {row['seq']}\nevent: {row['type']}\ndata: {payload}\n\n"
            state = manager.get(run_id) or {}
            if state.get("status") in ("done", "failed") and not rows:
                yield "event: end\ndata: {}\n\n"
                return
            if not rows:
                idle += 0.25
                if idle >= 10:
                    idle = 0
                    yield ": ping\n\n"
            else:
                idle = 0
            time.sleep(0.25)

    return Response(
        stream(),
        mimetype="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
