"""工具层测试：schema 合法性、分发与证据整理。"""

from main import app
from tools import TOOLS, dispatch


class _FakeResult:
    def __init__(self, status="ok", data=None):
        self.status = status
        self.data = data or {}


class _FakeExecutor:
    def __init__(self, data=None, status="ok"):
        self.data = data or {}
        self.status = status
        self.calls = []

    def run_skill(self, name, args):
        self.calls.append((name, args))
        return _FakeResult(self.status, self.data)


class _Ctx:
    def __init__(self, executor):
        self.settings = app.settings
        self.executor = executor
        self.session_factory = app.session_factory


def test_tools_schema_is_valid():
    names = set()
    for tool in TOOLS:
        assert tool["type"] == "function"
        fn = tool["function"]
        assert fn["name"] and fn["description"]
        names.add(fn["name"])
        params = fn["parameters"]
        assert params["type"] == "object"
        assert isinstance(params.get("properties"), dict)
    assert {"rag_retrieve", "rule_match", "knowledge_search", "knowledge_tree"} <= names


def test_dispatch_unknown_tool():
    out = dispatch(_Ctx(_FakeExecutor()), "nope", {})
    assert out["ok"] is False
    assert "未知工具" in out["summary"]


def test_evidence_of_maps_fields():
    from tools import _evidence_of

    rows = _evidence_of(
        [{"spec": "规范.pdf", "page": 4, "text": "排水设施检查", "chunk_id": 9}]
    )
    assert rows[0]["spec"] == "规范.pdf"
    assert rows[0]["page"] == 4
    assert rows[0]["chunk_id"] == 9


def test_rule_match_not_matched_is_explicit():
    ctx = _Ctx(_FakeExecutor({"matched": False}))
    out = dispatch(ctx, "rule_match", {"slope_no": "K1", "hazard_type": "崩塌", "params": {}})
    assert out["ok"] is True
    assert out["data"]["matched"] is False
    assert "未命中" in out["summary"]


def test_rule_match_missing_params():
    ctx = _Ctx(_FakeExecutor({"missing": ["k"]}, status="need_input"))
    out = dispatch(ctx, "rule_match", {"slope_no": "K1", "hazard_type": "崩塌", "params": {}})
    assert out["ok"] is False
    assert "k" in out["summary"]


def test_bad_json_arguments():
    out = dispatch(_Ctx(_FakeExecutor()), "rag_retrieve", "{not json")
    assert out["ok"] is False


def test_chat_memory_reads_db():
    client = app.test_client()
    sid = client.post("/api/session", json={}).get_json()["session_id"]
    client.post("/api/chat", json={"session_id": sid, "question": "你好"})

    out = dispatch(_Ctx(_FakeExecutor()), "chat_memory", {"session_id": sid, "limit": 5})
    assert out["ok"] is True
    assert out["data"]["turns"] >= 1
    assert "你好" in out["summary"]


def test_rag_retrieve_degrades_when_embed_unavailable():
    ctx = _Ctx(_FakeExecutor())
    ctx.settings = app.settings.model_copy(update={"embed_base_url": "http://127.0.0.1:9/v1"})
    out = dispatch(ctx, "rag_retrieve", {"query": "排水", "top_k": 3})
    assert out["ok"] is False
    assert "编码服务不可用" in out["summary"]
