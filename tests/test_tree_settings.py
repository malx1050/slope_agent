"""树形检索、本地 Laya 与用户设置测试（Flask）。"""

from core.local_laya import app as laya_app
from core.tree_rag import build_tree, lexical_search
from core.user_settings import UserSettings
from db.models import DocChunk, FileMeta
from main import app


def _make_file(sess, name="unit-test.pdf", project="测试项目", doc_type="case"):
    meta = FileMeta(
        file_name=name,
        file_path=name,
        project_id=project,
        doc_type=doc_type,
        library="rule" if doc_type == "rule" else "doc",
    )
    sess.add(meta)
    sess.flush()
    sess.add(
        DocChunk(
            file_meta_id=meta.id,
            project_id=project,
            chunk_idx=0,
            chunk_text="边坡排水设施检查与维护",
            page=4,
        )
    )
    sess.commit()
    return meta


def test_tree_is_flat_file_to_chunks():
    sess = app.session_factory()
    try:
        meta = _make_file(sess)
        tree = build_tree(sess, library="doc")

        node = next(n for n in tree["children"] if n["file_id"] == meta.id)
        assert node["kind"] == "file"
        assert node["chunks"] == 1
        assert node["summary"]

        chunk_node = node["children"][0]
        assert chunk_node["kind"] == "chunk"
        assert chunk_node["page"] == 4

        # 换库过滤后不应出现这份资料
        rule_tree = build_tree(sess, library="rule")
        assert all(n["file_id"] != meta.id for n in rule_tree["children"])

        hits = lexical_search(sess, "排水维护", library="doc")
        assert hits and hits[0]["page"] == 4
    finally:
        sess.close()


def test_chunk_edit_delete_and_versions():
    client = app.test_client()
    sess = app.session_factory()
    try:
        meta = _make_file(sess, name="editable.pdf", project="编辑测试")
        chunk_id = sess.query(DocChunk).filter_by(file_meta_id=meta.id).one().id
    finally:
        sess.close()

    resp = client.put(f"/api/knowledge/chunks/{chunk_id}", json={"text": "改过的内容"})
    assert resp.status_code == 200
    assert resp.get_json()["version"] == 2

    versions = client.get(f"/api/knowledge/chunks/{chunk_id}/versions").get_json()
    assert versions["history"] and versions["history"][0]["version"] == 1

    restored = client.post(
        f"/api/knowledge/chunks/{chunk_id}/restore", json={"version": 1}
    ).get_json()
    assert "排水设施" in restored["text"]

    assert client.delete(f"/api/knowledge/chunks/{chunk_id}").status_code == 200
    assert client.get(f"/api/knowledge/chunks/{chunk_id}").status_code == 404


def test_file_delete_removes_chunks():
    client = app.test_client()
    sess = app.session_factory()
    try:
        meta = _make_file(sess, name="to-delete.pdf", project="删除测试")
        file_id = meta.id
    finally:
        sess.close()

    out = client.delete(f"/api/knowledge/files/{file_id}").get_json()
    assert out["deleted"] == file_id
    assert client.get(f"/api/knowledge/files/{file_id}").status_code == 404


def test_model_library_crud_and_task_fallback(tmp_path):
    path = tmp_path / "settings.json"
    store = UserSettings(str(path))

    store.add_model("本地 Qwen", "http://127.0.0.1:11434/v1", "qwen2.5:7b", "secret")
    store.add_model("本地 BGE", "http://127.0.0.1:11434/v1", "bge-m3")
    public = store.get()
    assert len(public["models"]) == 2
    assert "api_key" not in public["models"][0]
    assert public["models"][0]["has_key"] is True

    first_id = public["models"][0]["id"]
    store.set_tasks({"laya": first_id, "embed": first_id, "gen": first_id})
    assert store.model_config("laya")["model"] == "qwen2.5:7b"

    # 删除正在使用的模型 → 任务自动回退到剩下的第一个
    store.delete_model(first_id)
    public = store.get()
    assert len(public["models"]) == 1
    fallback_id = public["models"][0]["id"]
    assert public["tasks"]["laya"] == fallback_id
    assert store.model_config("laya")["model"] == "bge-m3"

    # 修改名称与模型
    store.update_model(fallback_id, {"name": "改名后", "model": "m1"})
    assert store.get()["models"][0]["name"] == "改名后"
    assert store.model_config("embed")["model"] == "m1"


def test_legacy_settings_migrate(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text(
        '{"models": {"laya": {"base_url": "http://a/v1", "model": "m1"}},'
        ' "language": "zh-CN"}',
        encoding="utf-8",
    )
    store = UserSettings(str(path))
    models = store.get()["models"]
    assert len(models) == 1 and models[0]["model"] == "m1"
    assert store.model_config("laya")["base_url"] == "http://a/v1"


def test_local_laya_api():
    client = laya_app.test_client()
    assert client.get("/v1/models").status_code == 200

    tools = [{"type": "function", "function": {"name": "rag_retrieve", "parameters": {"type": "object"}}}]
    first = client.post(
        "/v1/chat/completions",
        json={"messages": [{"role": "user", "content": "查找排水资料"}], "tools": tools},
    ).get_json()
    calls = first["choices"][0]["message"]["tool_calls"]
    assert calls[0]["function"]["name"] == "rag_retrieve"

    second = client.post(
        "/v1/chat/completions",
        json={
            "messages": [
                {"role": "user", "content": "查找排水资料"},
                {"role": "tool", "tool_call_id": calls[0]["id"], "content": '{"data":{"chunks":[1,2]}}'},
            ],
            "tools": tools,
        },
    ).get_json()
    assert "2 条" in second["choices"][0]["message"]["content"]

    emb = client.post("/v1/embeddings", json={"input": ["排水", "边坡"]}).get_json()
    vectors = emb["data"]
    assert len(vectors) == 2 and len(vectors[0]["embedding"]) == 1024
    assert vectors[0]["embedding"] != vectors[1]["embedding"]


def test_knowledge_and_settings_routes():
    client = app.test_client()
    assert client.get("/api/knowledge/tree").status_code == 200
    assert client.get("/api/knowledge/search?q=排水").status_code == 200
    assert client.get("/api/settings").status_code == 200
    assert client.get("/api/knowledge/chunks/999999").status_code == 404
    assert client.get("/api/knowledge/files/999999").status_code == 404
