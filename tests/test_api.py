"""端到端接口测试（Flask test client）。"""

import json

from main import app


class _FakeDecider:
    """不调工具，直接流出一句文本，用于验证接口装配。"""

    def __init__(self, text: str = "已收到问题。"):
        self.text = text

    def stream_message(self, messages, tools=None, **kwargs):
        for i in range(0, len(self.text), 5):
            yield "content", self.text[i : i + 5]
        yield "tools", {}


def _session(client) -> str:
    return client.post("/api/session", json={}).get_json()["session_id"]


def test_chat_endpoint_end_to_end():
    app.agent.decider_client = _FakeDecider()
    client = app.test_client()

    sid = _session(client)
    assert sid.startswith("s_")

    resp = client.post("/api/chat", json={"session_id": sid, "question": "稳定性如何？"})
    assert resp.status_code == 200
    data = resp.get_json()
    assert "answer" in data
    for key in ("conclusion", "evidence", "notes", "trace_id"):
        assert key in data["answer"]


def test_chat_stream_returns_sse_events():
    app.agent.decider_client = _FakeDecider("流式回答测试")
    client = app.test_client()
    sid = _session(client)

    resp = client.post("/api/chat/stream", json={"session_id": sid, "question": "测试流式"})
    assert resp.status_code == 200
    assert resp.mimetype == "text/event-stream"

    body = resp.get_data(as_text=True)
    assert "event: start" in body
    assert "event: token" in body
    assert "event: answer" in body

    # answer 事件的 data 必须是完整 payload
    last = [b for b in body.split("\n\n") if b.startswith("event: answer")][-1]
    payload = json.loads(last.split("data: ", 1)[1])
    assert payload["answer"]["conclusion"] == "流式回答测试"


def test_chat_rejects_empty_question():
    client = app.test_client()
    assert client.post("/api/chat", json={"session_id": "s1", "question": "  "}).status_code == 400
    assert (
        client.post("/api/chat/stream", json={"session_id": "s1", "question": ""}).status_code == 400
    )


def test_health_and_skills():
    client = app.test_client()
    health = client.get("/api/health").get_json()
    assert health["skills_loaded"] >= 2
    assert health["tools"] >= 6
    names = {s["name"] for s in client.get("/api/skills").get_json()["skills"]}
    assert {"pdf_text_parse", "rule_match"} <= names


def test_upload_task_not_found():
    client = app.test_client()
    assert client.get("/api/upload-tasks/task_missing").status_code == 404


def test_index_renders_with_asset_version():
    client = app.test_client()
    resp = client.get("/")
    assert resp.status_code == 200
    assert "style.css?v=" in resp.get_data(as_text=True)
    assert resp.headers["Cache-Control"] == "no-store"

    react = client.get("/app")
    assert react.status_code == 200
    assert "app.js?v=" in react.get_data(as_text=True)


def test_session_crud_and_history():
    app.agent.decider_client = _FakeDecider("会话测试回答")
    client = app.test_client()

    sid = client.post("/api/session", json={}).get_json()["session_id"]
    client.post("/api/chat", json={"session_id": sid, "question": "排水检查包括什么？"})

    sessions = client.get("/api/sessions").get_json()["sessions"]
    row = next(s for s in sessions if s["session_id"] == sid)
    assert row["messages"] >= 2
    assert "排水检查" in row["title"]

    history = client.get(f"/api/sessions/{sid}/messages").get_json()["messages"]
    assert [m["role"] for m in history[:2]] == ["user", "assistant"]

    assert client.patch(f"/api/sessions/{sid}", json={"title": "改名了"}).status_code == 200
    assert any(
        s["title"] == "改名了" for s in client.get("/api/sessions").get_json()["sessions"]
    )

    assert client.delete(f"/api/sessions/{sid}").status_code == 200
    assert all(
        s["session_id"] != sid for s in client.get("/api/sessions").get_json()["sessions"]
    )
