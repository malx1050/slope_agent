"""编排层测试：流式 function calling 循环、证据汇总与降级。"""

import json

from core.errors import DecisionUnavailable
from main import app


class _ScriptedClient:
    """按脚本依次返回：文本片段或工具调用，模拟模型先调工具再作答。"""

    def __init__(self, script):
        self.script = list(script)
        self.seen = []

    def stream_message(self, messages, tools=None, **kwargs):
        self.seen.append(messages)
        if not self.script:
            yield "content", "没有更多内容"
            yield "tools", {}
            return

        item = self.script.pop(0)
        if isinstance(item, Exception):
            raise item
        if "content" in item:
            text = item["content"]
            for i in range(0, len(text), 6):
                yield "content", text[i : i + 6]
            yield "tools", {}
        else:
            yield "tools", item["calls"]


def _call(name, args, call_id="call_1"):
    return {0: {"id": call_id, "name": name, "arguments": json.dumps(args, ensure_ascii=False)}}


def _agent_with(client):
    app.agent.decider_client = client
    return app.agent


def _session() -> str:
    return app.test_client().post("/api/session", json={}).get_json()["session_id"]


def test_stream_yields_progress_and_answer():
    client = _ScriptedClient(
        [
            {"calls": _call("rag_retrieve", {"query": "排水", "top_k": 3})},
            {"content": "已整理检索结果。"},
        ]
    )
    agent = _agent_with(client)
    events = list(agent.run_stream(_session(), "排水检查包括什么？"))

    kinds = [e["event"] for e in events]
    assert kinds[0] == "start"
    assert "tool" in kinds
    assert kinds[-1] == "answer"

    answer = events[-1]["data"]["answer"]
    assert answer["trace_id"].startswith("t_")
    assert answer["conclusion"]
    # 第二轮必须带上 tool 结果，模型才能收尾
    assert any(m.get("role") == "tool" for m in client.seen[1])


def test_run_collects_answer_event():
    client = _ScriptedClient([{"content": "直接回答"}])
    agent = _agent_with(client)
    payload = agent.run(_session(), "你好")
    assert payload["answer"]["conclusion"] == "直接回答"


def test_decision_unavailable_degrades_gracefully():
    agent = _agent_with(_ScriptedClient([DecisionUnavailable("boom")]))
    payload = agent.run(_session(), "hi")
    assert payload["answer"]["conclusion"]
    assert "boom" in payload["answer"]["notes"]


def test_rule_result_drives_conclusion():
    client = _ScriptedClient(
        [
            {"calls": _call("rule_match", {"slope_no": "K1", "hazard_type": "x", "params": {"k": 1.27}})},
            {"content": "model answer"},
        ]
    )
    agent = _agent_with(client)
    payload = agent.run(_session(), "q")
    assert payload["answer"]["conclusion"]


def test_step_limit_stops_without_tool_calls():
    loop = [{"calls": _call("knowledge_tree", {})} for _ in range(20)]
    agent = _agent_with(_ScriptedClient(loop))
    payload = agent.run(_session(), "有哪些资料")
    assert payload["answer"]["conclusion"]
