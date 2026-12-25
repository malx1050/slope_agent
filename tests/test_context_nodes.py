"""多轮上下文与大纳节点接口的回归测试。"""

import json

from core import memory, runtime
from main import app


def _session() -> str:
    return app.test_client().post("/api/session", json={}).get_json()["session_id"]


def test_history_keeps_recent_turns():
    sid = _session()
    runtime.save_message(app.session_factory, sid, "user", "G209 有哪些危岩体？", "t1")
    runtime.save_message(
        app.session_factory,
        sid,
        "assistant",
        json.dumps({"answer": {"conclusion": "共 3 处危岩体", "notes": ""}}, ensure_ascii=False),
        "t1",
    )
    runtime.save_message(app.session_factory, sid, "user", "其危害是什么？", "t2")
    history = memory.build_history(app.session_factory, sid)
    assert history[0]["role"] == "user"
    assert "危岩体" in history[0]["content"]
    assert any(item["role"] == "assistant" and "3 处" in item["content"] for item in history)
